"""Mission plan drafting.

The operator states a goal ("clear the star thistle from the west bench before seed set with
two mowers"); the planner turns it, plus the project's zones, machines and existing plans,
into a structured draft the console shows for review. Two providers share one interface:

* ``ClaudePlanner`` calls Claude through the official SDK with a structured output schema.
  It is used whenever ``ANTHROPIC_API_KEY`` is configured.
* ``RulesPlanner`` is a deterministic fallback so the flow works without a key. Every draft
  says which one produced it; a rule-based draft is never presented as a model's.
"""

from __future__ import annotations

import json
import math
import re
import time
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any, Literal, NamedTuple, Protocol

from pydantic import BaseModel, Field, ValidationError

from app.config import Settings, get_settings
from app.schemas.agent import (
    AnswerValue,
    Cadence,
    Clarification,
    ClarificationOption,
    MachineClassId,
    PlanDraft,
    PlanDraftBody,
    PlanDraftRequest,
    PlanEstimates,
    PlannerMachine,
    PlannerStatus,
    PlannerZone,
    PlanStep,
    ZoneCoverage,
)
from app.schemas.scout import ScoutCapture
from app.services import coverage as coverage_service
from app.services.machine_classes import MACHINE_CLASSES

if TYPE_CHECKING:
    # The SDK is imported where it is called, not here. It is ~0.5 s of the API's ~1.9 s
    # import (`python -X importtime -c "import app.main"`), and app.api.deps reaches this
    # module on every boot -- including every worker process, every alembic run and every
    # boot of a deployment with no ANTHROPIC_API_KEY, none of which ever call the model.
    # tests/test_imports.py holds the line.
    import anthropic

# Assumed treatment rate for the rule-based estimate (a mid-size mower on brush); the note on
# every rules draft states it so the number is never taken as measured.
RULES_ACRES_PER_MACHINE_HOUR = 1.5
RULES_HOURS_PER_DAY = 8
RULES_MAX_ZONES = 3
ACRE_M2 = 4046.8564224
#: What one draft request may measure (a `SizingBudget`, shared by every `size_zones` call the
#: request makes): each outline once per spacing, at most SIZED_ZONES_MAX zones a call, no
#: outline over ZONE_VERTICES_MAX vertices (a Land boundary's limit), SIZED_VERTICES_MAX in all,
#: and no zone started once measuring has taken SIZING_BUDGET_S seconds. coverage.measure bounds
#: each outline's own work (it traces at most MAX_SPANS spans, under a second here), so a request
#: measures for about the budget plus one zone at most. A zone past these is sized by its acres
#: at the assumed rate, as a zone without an outline is, and the draft names it and says why.
SIZED_ZONES_MAX = 20
ZONE_VERTICES_MAX = 20_000
SIZED_VERTICES_MAX = 50_000
SIZING_BUDGET_S = 10.0
_clock = time.monotonic
# Zones sized from their outlines use the assumed machine classes in machine_classes.json
# (speeds, swaths, the drone's camera); the acre rate above is for zones without one.

CADENCE_WORDS: dict[Cadence, tuple[str, ...]] = {
    "daily": ("daily", "every day", "each day"),
    "weekly": ("weekly", "every week", "each week"),
    "monthly": ("monthly", "every month", "each month", "once a month", "per month"),
    "seasonal": ("seasonal", "every season", "each season", "per season", "spring and"),
}

NUMBER_WORDS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
}


class PlannerError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code


class Planner(Protocol):
    def status(self) -> PlannerStatus: ...

    def draft(self, request: PlanDraftRequest) -> PlanDraft: ...


def _today(request: PlanDraftRequest) -> date:
    return request.today or date.today()


def _mentioned(text: str, candidates: list[tuple[str, str]]) -> list[str]:
    """Ids whose id or name appears in the text (word-bounded, case-insensitive). A name that
    leads with its id ("Z-14 West grassland", "TR-04 Kestrel") also answers to the rest of it,
    which is how people say it: "mow the west grassland", "send Kestrel"."""
    lower = text.lower()
    found: list[str] = []
    for identifier, name in candidates:
        rest = name[len(identifier) :].strip() if name.startswith(f"{identifier} ") else ""
        for needle in (identifier, name, rest if len(rest) >= 4 else ""):
            if needle and re.search(rf"(?<![\w-]){re.escape(needle.lower())}(?![\w-])", lower):
                if identifier not in found:
                    found.append(identifier)
                break
    return found


def _requested_count(text: str, nouns: str) -> int | None:
    match = re.search(rf"\b(\d+|{'|'.join(NUMBER_WORDS)})\s+(?:{nouns})\b", text.lower())
    if not match:
        return None
    token = match.group(1)
    return int(token) if token.isdigit() else NUMBER_WORDS[token]


EXCLUDE_WORDS = r"skip|without|drop|remove|exclude|except|not|no|leave out|leave"


def _excluded(text: str, candidates: list[tuple[str, str]]) -> list[str]:
    """Ids named right after an exclusion word ("skip Z-21", "without TR-07, TR-12")."""
    lower = text.lower()
    out: list[str] = []
    for match in re.finditer(
        rf"\b(?:{EXCLUDE_WORDS})\b((?:\s+(?:and\s+|,\s*)?[\w-]+){{1,4}})", lower
    ):
        for identifier in _mentioned(match.group(1), candidates):
            if identifier not in out:
                out.append(identifier)
    return out


def _cadence(text: str) -> Cadence:
    lower = text.lower()
    for cadence, words in CADENCE_WORDS.items():
        if any(word in lower for word in words):
            return cadence
    return "once"


def _label(identifier: str, name: str) -> str:
    """ "Z-14 West bench" once, whether or not the name already carries the id. Land zones
    ("L-…", "LA-…") have opaque ids, so they go by their name alone."""
    if identifier.startswith(("L-", "LA-")):
        return name
    return name if name.startswith(identifier) else f"{identifier} {name}"


def _lower_first(text: str) -> str:
    """A class label inside a sentence: "a mapping drone, Mavic 3 Enterprise class (assumed)"."""
    return text[:1].lower() + text[1:]


def _task_family(task: str) -> str:
    """ "Mow pass 2" and "Mow thistle" share the family "mow"."""
    words = re.findall(r"[a-z]+", task.lower())
    return words[0] if words else ""


class Rate(NamedTuple):
    acres_per_hour: float
    note: str


def _learned_rate(task: str, request: PlanDraftRequest) -> Rate | None:
    """The rate the work log measured for this task's family, if it has one."""
    family = _task_family(task)
    for rate in request.rates:
        if _task_family(rate.task) == family and family:
            who = f" ({', '.join(rate.machine_ids[:3])})" if rate.machine_ids else ""
            return Rate(
                rate.acres_per_machine_hour,
                f"{family.capitalize()}: {rate.acres_per_machine_hour:.1f} acres per machine-hour, "
                f"learned from {rate.samples} logged run{'s' if rate.samples != 1 else ''}{who}.",
            )
    return None


def _rate_for(task: str, request: PlanDraftRequest) -> Rate:
    learned = _learned_rate(task, request)
    if learned is not None:
        return learned
    family = _task_family(task)
    return Rate(
        RULES_ACRES_PER_MACHINE_HOUR,
        f"{family.capitalize() or 'Treatment'}: {RULES_ACRES_PER_MACHINE_HOUR:g} acres per "
        "machine-hour assumed (no logged runs for this task yet).",
    )


def _busy_machines(request: PlanDraftRequest, start: date, end: date) -> dict[str, str]:
    """Machines another plan books inside [start, end) → the title that books them."""
    busy: dict[str, str] = {}
    for plan in request.existing_plans:
        if plan.status in {"done", "cancelled"}:
            continue
        for window in plan.busy:
            if window.start_date < end and start < window.end_date:
                busy.setdefault(window.machine_id, plan.title)
    return busy


def _answer_number(answers: dict[str, AnswerValue], key: str) -> float | None:
    value = answers.get(key)
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


def _answer_text(answers: dict[str, AnswerValue], key: str) -> str | None:
    value = answers.get(key)
    return value if isinstance(value, str) else None


SURVEY_WORDS = ("survey", "inspect", "map", "scan", "photograph", "image")
# Looking words people use for routine checks ("monitor the fence every week"). Matched as
# whole words, with their endings, so "county road" and "checkpoint" stay treatment goals.
SURVEY_VERBS = re.compile(
    r"\b(?:monitor(?:s|ed|ing)?|patrol(?:s|led|ling)?|check(?:s|ed|ing)?"
    r"|watch(?:es|ed|ing)?|count(?:s|ed|ing)?|scout(?:s|ed|ing)?)\b"
)
SCAN_WORDS = (
    "3d scan",
    "3-d scan",
    "scan",
    "photogrammetry",
    "splat",
    "gaussian",
    "lidar",
    "point cloud",
    "mesh",
    "3d model",
    "reconstruct",
    "digital twin",
)
TREATMENT_WORDS = ("mow", "cut", "clear", "spray", "treat", "drill", "seed", "till", "remove")
DEADLINE_WORDS = r"\b(by|before|until|within|deadline|this week|this month|today|tomorrow)\b"

TaskKind = Literal["scan", "survey", "treat"]

# Capture rate for a 3D scan, acres per machine-hour, by ground sample distance (cm per
# pixel): finer detail flies lower with more overlap, so it covers less ground per hour.
SCAN_ACRES_PER_HOUR = {"1": 6.0, "2": 20.0, "5": 50.0}
# Rough flight height for that detail with a 24 MP mapping camera, metres above ground.
SCAN_HEIGHT_M = {"1": 35, "2": 70, "5": 175}
SCAN_OUTPUTS = {
    "mesh": "textured mesh",
    "splat": "gaussian splat",
    "pointcloud": "point cloud",
    "ortho": "orthomosaic and elevation model",
}


def _task_kind(text: str) -> TaskKind:
    """What the goal is: a 3D scan (capture and reconstruct), a survey (look and report) or a
    treatment (do something to the ground)."""
    lower = text.lower()
    if any(w in lower for w in TREATMENT_WORDS):
        return "treat"
    if any(w in lower for w in SCAN_WORDS):
        return "scan"
    if any(w in lower for w in SURVEY_WORDS) or SURVEY_VERBS.search(lower):
        return "survey"
    return "treat"


def _is_survey(text: str) -> bool:
    return _task_kind(text) != "treat"


def _choice(value: str, label: str) -> ClarificationOption:
    return ClarificationOption(value=value, label=label)


def _title(goal: str) -> str:
    text = re.sub(r"\s+", " ", goal.strip()).rstrip(".!")
    text = text[0].upper() + text[1:] if text else "New plan"
    return text if len(text) <= 72 else text[:69].rstrip() + "…"


# Which assumed machine class does the work: seeding takes the seed drill, other treatment the
# mower; looking is flown by the mapping drone unless the goal puts it on the ground.
SEED_WORDS = re.compile(r"\b(seed|reseed|drill|sow)")
GROUND_SURVEY_WORDS = re.compile(r"\b(rover|on foot|walk|drive|ground survey)\b")
# The survey detail question scales the flying (finer detail, lower and slower), as it does
# for zones sized by acres; 5 cm is the default and flies at the drone class's altitude.
SURVEY_DETAIL_EFFORT = {"2": 2.0, "5": 1.0, "10": 0.5}
NOT_A_ROUTE = (
    "sized from the outline, not a field-ready route (no obstacles, slope or headland turns)"
)


# A goal that asks for the air keeps a survey in the air whatever the fleet is.
FLIGHT_WORDS = re.compile(r"\b(fly|flown|flight|from the air|aerial|drone|uav)")


def _machine_class(kind: TaskKind, text: str) -> MachineClassId:
    lower = text.lower()
    if kind == "treat":
        return "seeder" if SEED_WORDS.search(lower) else "mower"
    if kind == "survey" and GROUND_SURVEY_WORDS.search(lower):
        return "survey"
    return "drone"


# What a machine's model or name says it is, for the class of work a draft is sized for: a
# draft that mows should take the mowers, not whichever machines happen to be idle.
CLASS_FIT: dict[MachineClassId, re.Pattern[str]] = {
    "mower": re.compile(r"\b(mow|mower|brush ?cutter)", re.I),
    "seeder": re.compile(r"\b(seed|seeder|drill)", re.I),
    "survey": re.compile(r"\b(survey|scout|rover)", re.I),
    "drone": re.compile(r"\b(drone|uav|mavic|matrice|quadcopter)", re.I),
}


def _fits(machine: PlannerMachine, machine_class: MachineClassId) -> bool:
    return CLASS_FIT[machine_class].search(f"{machine.model} {machine.name}") is not None


def _grounded(machine: PlannerMachine) -> bool:
    """A machine its model or name says works on the ground (a mower, drill or scout rover).
    One that says nothing is not assumed either way."""
    return not _fits(machine, "drone") and any(
        _fits(machine, c) for c in ("mower", "seeder", "survey")
    )


def _work_class(
    kind: TaskKind,
    text: str,
    machines: list[PlannerMachine],
    crew: list[str] | None = None,
) -> MachineClassId:
    """The class a draft is crewed by and sized for. The words choose it, and the crew (before
    there is one, the fleet) has the last say on a survey the words would fly: with no drone
    in it and a survey rover that can do it, the survey is driven at the survey rover's
    assumptions rather than sized as a flight nobody here can make. A scan, or a survey asked
    for from the air, stays a flight."""
    words = _machine_class(kind, text)
    if words != "drone" or kind != "survey" or FLIGHT_WORDS.search(text.lower()):
        return words
    pool = [m for m in machines if m.id in crew] if crew else machines
    if any(_fits(m, "drone") for m in pool) or not any(_fits(m, "survey") for m in pool):
        return words
    return "survey"


def _no_flyer(machines: list[PlannerMachine]) -> bool:
    """Every machine in the fleet works on the ground, so a flight has no one to fly it."""
    return bool(machines) and all(_grounded(m) for m in machines)


def _distance(metres: float) -> str:
    return f"{metres / 1000:,.1f} km" if metres >= 1000 else f"{metres:,.0f} m"


def _hours_text(hours: float) -> str:
    """Machine-hours as the card prints them: small runs keep their minutes visible."""
    if hours < 0.1:
        return f"{hours:.2f}"
    return f"{hours:.1f}" if hours < 10 else f"{hours:,.0f}"


def _coverage_effort(
    kind: TaskKind,
    machine: MachineClassId,
    answers: dict[str, AnswerValue],
    *,
    captured: bool = False,
) -> tuple[float, str]:
    """Multipliers the answers put on a measured path, and how the basis says so. Survey
    detail scales flying only: a ground rover's path does not change with camera detail, and
    a scout area's own capture numbers already say how it is flown."""
    if captured:
        return 1.0, ""
    if kind == "treat" and _answer_text(answers, "passes") == "two":
        return 2.0, ", doubled for a second pass"
    if kind == "scan" and (_answer_text(answers, "views") or "oblique") == "oblique":
        return 2.0, ", doubled for oblique passes"
    detail = _answer_text(answers, "resolution")
    if kind == "survey" and machine == "drone" and detail in SURVEY_DETAIL_EFFORT and detail != "5":
        effort = SURVEY_DETAIL_EFFORT[detail]
        return effort, f", {effort:g} times the flying for {detail} cm detail"
    return 1.0, ""


class SizingBudget:
    """What one draft request may still measure (see SIZED_ZONES_MAX): one per request, so a
    request that sizes its zones twice (the model's context, then its draft) spends one budget,
    and an outline it already measured at a spacing is not measured again."""

    def __init__(self) -> None:
        #: Seconds spent measuring (not the model's turn between a request's two calls).
        self.seconds = 0.0
        self.vertices = 0
        self._measured: dict[tuple[str, float], coverage_service.Coverage | None] = {}
        #: Outlined zones left to their acres, and why.
        self.unmeasured: dict[str, str] = {}

    def measure(self, zone: PlannerZone, spacing: float) -> coverage_service.Coverage | None:
        key = (zone.id, spacing)
        if key in self._measured:
            return self._measured[key]
        assert zone.geometry is not None
        if self.seconds > SIZING_BUDGET_S:
            self.unmeasured[zone.id] = (
                f"past the {SIZING_BUDGET_S:g} seconds one draft spends measuring"
            )
            return None
        count = _vertex_count(zone.geometry.coordinates)
        if count > ZONE_VERTICES_MAX:
            self.unmeasured[zone.id] = f"more than {ZONE_VERTICES_MAX:,} outline points"
            return None
        if self.vertices + count > SIZED_VERTICES_MAX:
            self.unmeasured[zone.id] = (
                f"past the {SIZED_VERTICES_MAX:,} outline points one draft measures"
            )
            return None
        self.vertices += count
        started = _clock()
        measured = coverage_service.measure(zone.geometry.model_dump(mode="json"), spacing)
        self.seconds += _clock() - started
        self._measured[key] = measured
        return measured

    def notes(self, zone_ids: list[str], covered: set[str], names: dict[str, str]) -> list[str]:
        """One line per reason naming the zones in `zone_ids` sized by acres for it."""
        by_reason: dict[str, list[str]] = {}
        for zone_id in dict.fromkeys(zone_ids):
            reason = self.unmeasured.get(zone_id)
            if reason and zone_id not in covered:
                by_reason.setdefault(reason, []).append(_label(zone_id, names.get(zone_id, "")))
        lines = []
        for reason, labels in by_reason.items():
            shown = labels[:6] + ([f"{len(labels) - 6} more"] if len(labels) > 6 else [])
            listed = f"{', '.join(shown[:-1])} and {shown[-1]}" if len(shown) > 1 else shown[0]
            sized = (
                "is sized from its acres, not its outline"
                if len(labels) == 1
                else "are sized from their acres, not their outlines"
            )
            lines.append(f"{listed} {sized}: {reason}.")
        return lines


#: An orbit re-scan flies this many rings (UX rule of thumb: one high, one low, both at the
#: stand-off), and aims the camera at the outline's foot.
ORBIT_RINGS = 2
#: Nearer than this an orbit is not flown, however steep the camera (a UX floor, metres).
ORBIT_MIN_STANDOFF_M = 5.0


def _orbit_standoff_m(capture: ScoutCapture) -> float:
    """How far out an orbit flies: where a camera pitched `gimbal_pitch_deg` down from
    `altitude_m` looks at the ground (the outline's foot), but never nearer than
    `ORBIT_MIN_STANDOFF_M`."""
    pitch = math.radians(-capture.gimbal_pitch_deg)
    reach = capture.altitude_m / math.tan(pitch) if pitch < math.pi / 2 else 0.0
    return max(ORBIT_MIN_STANDOFF_M, reach)


def _size_zone(
    zone: PlannerZone,
    kind: TaskKind,
    machine: MachineClassId,
    answers: dict[str, AnswerValue],
    *,
    absent: bool = False,
    budget: SizingBudget | None = None,
) -> ZoneCoverage | None:
    """One zone's path and machine-hours from its outline under the assumed machine class;
    `absent` says the fleet has no machine of that class, and the basis says so too. None when
    the zone has no outline, or (`budget.unmeasured` says why) no room left to measure it."""
    if zone.geometry is None:
        return None
    flown_at: float | None = None
    capture = zone.capture if machine == "drone" else None
    if capture is not None:
        # A scout area ("Lift the fog", "Re-scan weak areas") is flown at the capture numbers
        # it carries, the ones its exported route uses: lines one image footprint apart,
        # less the side overlap.
        drone = MACHINE_CLASSES.drone
        altitude = capture.altitude_m
        spacing = drone.footprint_width_m(altitude) * (1 - capture.side_overlap)
        speed, turn, label, flown_at = capture.speed_ms, 0.0, drone.label, altitude
        how = (
            f"{altitude:g} m above take-off, lines {spacing:.0f} m apart for "
            f"{capture.side_overlap * 100:g} % side overlap, the area's scout capture"
        )
        if capture.pattern == "oblique":
            how = (
                f"two crossing passes of {altitude:g} m lines {spacing:.0f} m apart, camera "
                f"{-capture.gimbal_pitch_deg:g}° down, the area's oblique re-scan"
            )
        elif capture.pattern == "orbit":
            how = (
                f"two rings {_orbit_standoff_m(capture):.0f} m out at {altitude:g} m above "
                f"take-off, camera {-capture.gimbal_pitch_deg:g}° down, the area's orbit re-scan"
            )
    elif machine == "drone":
        drone = MACHINE_CLASSES.drone
        detail = _answer_text(answers, "resolution")
        gsd = detail if kind == "scan" and detail in SCAN_HEIGHT_M else "2"
        altitude = float(SCAN_HEIGHT_M[gsd]) if kind == "scan" else drone.altitude_agl_m
        spacing = drone.line_spacing_m(altitude)
        speed, turn, label, flown_at = drone.speed_mps, 0.0, drone.label, altitude
        how = (
            f"{altitude:g} m above ground, lines {spacing:.0f} m apart for "
            f"{drone.sidelap_pct:g} % side overlap"
        )
    else:
        ground = MACHINE_CLASSES.ground(machine)
        spacing, speed, turn, label = ground.swath_m, ground.speed_mps, ground.turn_s, ground.label
        how = f"{spacing:g} m swath"
    measured = (budget or SizingBudget()).measure(zone, spacing)
    if measured is None:
        return None
    length, passes, spans = measured.length_m, measured.passes, measured.spans
    transit = measured.transit_m
    orbit: float | None = None
    if capture is not None and capture.pattern == "oblique" and measured.kind == "area":
        # Two crossing sets of the same lines (a UX rule of thumb for obliques): twice the
        # lanes, the second set at right angles to the first.
        length, passes, spans, transit = length * 2, passes * 2, spans * 2, transit * 2
    elif capture is not None and capture.pattern == "orbit":
        ring = coverage_service.orbit_length_m(
            zone.geometry.model_dump(mode="json"), _orbit_standoff_m(capture)
        )
        if ring is not None:
            orbit = ring
            length, passes, spans, transit = ring * ORBIT_RINGS, ORBIT_RINGS, ORBIT_RINGS, 0.0
    both_sides = measured.kind == "line" and kind == "treat"
    if both_sides:
        # A treatment along a line works one pass each side of it.
        length, passes, spans = length * 2, 2, 2
    effort, effort_note = _coverage_effort(kind, machine, answers, captured=capture is not None)
    hours = ((length + transit) / speed + spans * turn) / 3600 * effort
    timing = f"{turn:g} s per turn" if turn else "turns not timed"
    if orbit is not None:
        path = f"{_distance(length)} in {ORBIT_RINGS} rings of {_distance(orbit)} ({how})"
    elif measured.kind == "line":
        path = f"{_distance(measured.length_m)} along the line" + (
            ", one pass each side" if both_sides else ""
        )
    else:
        path = f"{_distance(length)} in {passes:,} passes ({how})"
        if measured.capped:
            path += ", spacing widened to stay under 5,000 passes"
        if measured.estimated:
            path += (
                f", length from the area over the spacing ({spans:,} stretches, too many to "
                "trace one by one)"
            )
    basis = (
        f"{zone.name}: {path} at {speed:g} m/s, {timing}{effort_note} → "
        f"{_hours_text(hours)} machine-hours per run; {label}"
        f"{', not in this fleet' if absent else ''}, {NOT_A_ROUTE}."
    )
    return ZoneCoverage(
        zone_id=zone.id,
        kind=measured.kind,
        machine_class=machine,
        area_m2=measured.area_m2,
        length_m=length,
        transit_m=transit,
        passes=passes,
        spans=spans,
        spacing_m=measured.spacing_m,
        altitude_m=flown_at,
        speed_mps=speed,
        turn_s=turn,
        hours=hours,
        capped=measured.capped,
        basis=basis[:600],
    )


def size_zones(
    request: PlanDraftRequest,
    zone_ids: list[str],
    kind: TaskKind,
    answers: dict[str, AnswerValue],
    crew: list[str] | None = None,
    budget: SizingBudget | None = None,
) -> list[ZoneCoverage]:
    """Coverage for every zone in scope that came with an outline, within the request's
    measuring budget (SIZED_ZONES_MAX; `budget.unmeasured` names the zones it left out); the
    rest are sized by acres. The class is the crew's (`_work_class`), so the hours are for the
    machines that do it."""
    budget = budget or SizingBudget()
    text = request.goal if not request.refinement else f"{request.goal}\n{request.refinement}"
    machine = _work_class(kind, text, request.machines, crew)
    absent = machine == "drone" and _no_flyer(request.machines)
    zone_by_id = {z.id: z for z in request.zones}
    outlined = [
        zone_by_id[z]
        for z in dict.fromkeys(zone_ids)
        if z in zone_by_id and zone_by_id[z].geometry is not None
    ]
    for zone in outlined[SIZED_ZONES_MAX:]:
        budget.unmeasured[zone.id] = f"past the {SIZED_ZONES_MAX} outlines one draft measures"
    sized = (
        _size_zone(zone, kind, machine, answers, absent=absent, budget=budget)
        for zone in outlined[:SIZED_ZONES_MAX]
    )
    return [c for c in sized if c is not None]


def _vertex_count(coordinates: Any) -> int:
    """Positions in a GeoJSON coordinates array (a Point's is one)."""
    if not coordinates or not isinstance(coordinates[0], list):
        return 1
    return sum(_vertex_count(item) for item in coordinates)


def _path_assumption(
    coverage: list[ZoneCoverage],
    names: dict[str, str],
    cadence: Cadence,
    *,
    no_flyer: bool = False,
) -> str:
    """The one persisted line that says how outline-sized hours were reached (the structured
    coverage lives on the draft only; assumptions are what an approved plan keeps)."""
    labels: dict[str, None] = {}
    for c in coverage:
        label = getattr(MACHINE_CLASSES, c.machine_class).label
        absent = ", not in this fleet" if no_flyer and c.machine_class == "drone" else ""
        labels[_lower_first(label) + absent] = None
    parts = "; ".join(
        f"{names.get(c.zone_id, c.zone_id)} {_distance(c.length_m)} at {c.speed_mps:g} m/s"
        for c in coverage
    )
    repeat = "" if cadence == "once" else f"; it repeats {cadence}"
    return (
        f"Path from the outline: {parts}, by a {' and a '.join(labels)}. Speeds, spacing and "
        f"turns are assumed, not measured, and this is not a field-ready route. Estimates are "
        f"for one run{repeat}."
    )


class RulesPlanner:
    """Deterministic drafter: zones and machines named in the goal (or the operator's
    pre-selection), untreated zones otherwise, idle machines first, a survey / treat / verify
    sequence and an estimate from an assumed treatment rate."""

    def status(self) -> PlannerStatus:
        return PlannerStatus(configured=False, provider="rules", model=None)

    def draft(self, request: PlanDraftRequest) -> PlanDraft:
        text = request.goal if not request.refinement else f"{request.goal}\n{request.refinement}"
        answers = request.answers
        zone_ids = self._zones(request, text)
        machine_ids = self._machines(request, text)
        cadence = (
            _cadence(request.refinement or "")
            if request.refinement and _cadence(request.refinement) != "once"
            else _cadence(text)
        )
        cadence_answer = _answer_text(answers, "cadence")
        if cadence_answer in {"once", "daily", "weekly", "monthly", "seasonal"}:
            cadence = cadence_answer  # type: ignore[assignment]
        kind = _task_kind(text)
        work = _work_class(kind, text, request.machines, machine_ids)
        no_flyer = work == "drone" and _no_flyer(request.machines)
        # Answers that scale the work: survey detail (flying only), scan detail and views,
        # treatment passes.
        effort = 1.0
        resolution = _answer_text(answers, "resolution")
        if kind == "survey" and work == "drone" and resolution in SURVEY_DETAIL_EFFORT:
            effort *= SURVEY_DETAIL_EFFORT[resolution]
        passes = _answer_text(answers, "passes")
        if kind == "treat" and passes == "two":
            effort *= 2.0
        gsd = resolution if kind == "scan" and resolution in SCAN_ACRES_PER_HOUR else "2"
        views = _answer_text(answers, "views") or "oblique"
        if kind == "scan" and views == "oblique":
            effort *= 2.0
        today = _today(request)
        zone_by_id = {z.id: z for z in request.zones}
        if kind == "scan":
            scan_rate = Rate(
                SCAN_ACRES_PER_HOUR[gsd],
                f"Capture: {SCAN_ACRES_PER_HOUR[gsd]:g} acres per machine-hour at {gsd} cm per "
                f"pixel from about {SCAN_HEIGHT_M[gsd]} m, 80/70 % overlap"
                + ("; oblique passes double the flying." if views == "oblique" else "."),
            )
            rate_by_zone = dict.fromkeys(zone_ids, scan_rate)
        else:
            rate_by_zone = {z: _rate_for(zone_by_id[z].task, request) for z in zone_ids}
        # Zones with an outline are sized from it (path length over the assumed machine class's
        # speed, plus turns), unless the work log measured a rate for the task: a measured rate
        # still sets an area's hours, and the coverage says so. The rest keep the acre rate.
        budget = SizingBudget()
        coverage = size_zones(request, zone_ids, kind, answers, machine_ids, budget)
        rated_notes: list[str] = []
        for index, measured in enumerate(coverage):
            learned = (
                _learned_rate(zone_by_id[measured.zone_id].task, request)
                if kind != "scan"
                else None
            )
            if learned is None or measured.kind != "area" or not measured.area_m2:
                continue
            rated = measured.area_m2 / ACRE_M2 / learned.acres_per_hour * effort
            rated_notes.append(learned.note)
            coverage[index] = measured.model_copy(
                update={
                    "hours": rated,
                    "basis": (
                        f"{zone_by_id[measured.zone_id].name}: {_hours_text(rated)} machine-hours "
                        f"at the measured rate. {learned.note} The path, "
                        f"{_distance(measured.length_m)} in {measured.passes:,} passes, is shown "
                        "for reference."
                    )[:600],
                }
            )
        covered = {c.zone_id: c for c in coverage}
        rate_sized = [z for z in zone_ids if z not in covered]
        acres = sum(
            (covered[z.id].area_m2 or 0) / ACRE_M2 if z.id in covered else z.acres
            for z in request.zones
            if z.id in zone_ids
        )
        machine_count = max(1, len(machine_ids))
        hours = (
            sum(
                zone_by_id[z].acres / rate_by_zone[z].acres_per_hour
                for z in rate_sized
                if zone_by_id[z].acres
            )
            * effort
        ) + sum(c.hours for c in coverage)
        days = max(1, math.ceil(hours / (machine_count * RULES_HOURS_PER_DAY))) if hours else 1
        output = _answer_text(answers, "output") or "mesh"
        output_name = SCAN_OUTPUTS.get(output, SCAN_OUTPUTS["mesh"])
        gcp = _answer_text(answers, "gcp") == "yes"
        zone_names = ", ".join(_label(zone_by_id[z].id, zone_by_id[z].name) for z in zone_ids)
        if kind == "scan":
            first_detail = (
                f"Lay out flight lines over {zone_names or 'the area'} at about "
                f"{SCAN_HEIGHT_M[gsd]} m above ground for {gsd} cm per pixel with 80 % forward "
                "and 70 % side overlap"
                + (
                    ", plus oblique passes at 45° from four headings so walls and canopy "
                    "reconstruct."
                    if views == "oblique"
                    else "."
                )
                + " Check airspace, light and wind for the capture days."
            )
            first_title = "Capture plan"
        elif kind == "survey":
            first_title = "Survey plan"
            first_detail = f"Lay out the survey lines over {zone_names or 'the area'} and " + (
                "confirm access, airspace and the detail level before flying."
                if work == "drone"
                else "confirm access, gates and crossings before driving them."
            )
        else:
            first_title = "Survey pass"
            first_detail = (
                "Fly or drive the boundary of every zone in scope and confirm access, "
                "obstacles and current cover before treatment starts."
            )
        steps = [
            PlanStep(
                title=first_title,
                detail=first_detail,
                machine_ids=machine_ids[:1],
                zone_id=zone_ids[0] if zone_ids else None,
                when=f"Day 1 · {today.isoformat()}",
                start_day=0,
                days=1,
            )
        ]
        if kind == "scan" and gcp:
            steps.append(
                PlanStep(
                    title="Ground control",
                    detail="Place at least five ground control markers around each area and log "
                    "their positions, so the model registers to the map to within a few "
                    "centimetres.",
                    machine_ids=[],
                    zone_id=zone_ids[0] if zone_ids else None,
                    when="Day 1",
                    start_day=0,
                    days=1,
                )
            )
        # Zones run in parallel, one crew each, from day 2; a crew's zone takes as many days
        # as its acreage needs at the assumed rate, and a crew with two zones does them in turn.
        last_day = 1
        # Each crew starts its next zone the day after it finishes the previous one.
        crew_free_day = dict.fromkeys(machine_ids, 1)
        for index, zone_id in enumerate(zone_ids):
            zone = zone_by_id[zone_id]
            # Machines are spread over the zones round-robin, so three mowers on two zones put
            # two on the bigger first zone rather than leaving one idle.
            crew = [m for j, m in enumerate(machine_ids) if j % max(1, len(zone_ids)) == index]
            if not crew and machine_ids:
                crew = [machine_ids[index % machine_count]]
            sized = covered.get(zone_id)
            zone_hours = (
                sized.hours
                if sized
                else zone.acres / rate_by_zone[zone_id].acres_per_hour * effort
                if zone.acres
                else 0.0
            )
            zone_acres = round((sized.area_m2 or 0) / ACRE_M2, 1) if sized else zone.acres
            zone_days = (
                max(1, math.ceil(zone_hours / (max(1, len(crew)) * RULES_HOURS_PER_DAY)))
                if zone_hours
                else 1
            )
            start_day = max([crew_free_day.get(m, 1) for m in crew] or [1])
            for m in crew:
                crew_free_day[m] = start_day + zone_days
            last_day = max(last_day, start_day + zone_days)
            span = f"Day {start_day + 1}" + (f"-{start_day + zone_days}" if zone_days > 1 else "")
            hours_note = (
                f" ({_hours_text(zone_hours)} machine-hours)."
                if sized
                else f" ({zone_hours:.0f} machine-hours)."
                if zone_hours
                else "."
            )
            if kind == "scan":
                title = f"Capture {_label(zone.id, zone.name)}"
                detail = (
                    f"Fly the lines over {zone_acres:g} acres at {gsd} cm per pixel"
                    + (" with obliques" if views == "oblique" else "")
                    + hours_note
                )
            elif kind == "survey":
                title = f"Survey {_label(zone.id, zone.name)}"
                detail = f"Survey across {zone_acres:g} acres" + hours_note
            else:
                title = f"Treat {_label(zone.id, zone.name)}"
                detail = (zone.task or "Treatment") + f" across {zone_acres:g} acres" + hours_note
            if sized and sized.kind == "line":
                # A mapped line (a fence) is followed, not covered: say how far.
                line_m = sized.length_m / 2 if sized.passes == 2 else sized.length_m
                detail = (
                    f"Follow {_distance(line_m)} of {zone.name}"
                    + (" on both sides" if sized.passes == 2 else "")
                    + hours_note
                )
            steps.append(
                PlanStep(
                    title=title,
                    detail=detail,
                    machine_ids=crew,
                    zone_id=zone.id,
                    when=span,
                    start_day=start_day,
                    days=zone_days,
                )
            )
        if kind == "scan":
            processing_days = max(1, math.ceil(hours / RULES_HOURS_PER_DAY)) if hours else 1
            steps.append(
                PlanStep(
                    title="Reconstruction",
                    detail=f"Process the imagery into a {output_name}: about "
                    f"{max(1, round(hours * 3)):g} h of compute on a workstation or in the cloud, "
                    "not machine time.",
                    machine_ids=[],
                    zone_id=None,
                    when=f"Day {last_day + 1}"
                    + (f"-{last_day + processing_days}" if processing_days > 1 else ""),
                    start_day=last_day,
                    days=processing_days,
                )
            )
            steps.append(
                PlanStep(
                    title="Register and QA",
                    detail="Align the model to the map"
                    + (" on the ground control markers" if gcp else " on the GPS tags")
                    + ", check for holes and drift against the previous scan, and publish it "
                    "as a site representation.",
                    machine_ids=[],
                    zone_id=None,
                    when=f"Day {last_day + processing_days + 1}",
                    start_day=last_day + processing_days,
                    days=1,
                )
            )
            last_day += processing_days
        elif kind == "survey":
            steps.append(
                PlanStep(
                    title="Review and report",
                    detail="Review the imagery, flag findings and log them against each zone.",
                    machine_ids=[],
                    zone_id=None,
                    when=f"Day {last_day + 1}",
                    start_day=last_day,
                    days=1,
                )
            )
        else:
            steps.append(
                PlanStep(
                    title="Verification pass",
                    detail="Capture imagery over the treated zones and log residual cover "
                    "against the target.",
                    machine_ids=machine_ids[:1],
                    zone_id=None,
                    when=f"Day {last_day + 1}",
                    start_day=last_day,
                    days=1,
                )
            )
        days = max(days, last_day + 1)
        risks: list[str] = []
        end = today + timedelta(days=days)
        busy = _busy_machines(request, today, end)
        for machine_id in machine_ids:
            if machine_id in busy:
                risks.append(
                    f"{machine_id} is already booked by “{busy[machine_id]}” in this window."
                )
        for machine in request.machines:
            if machine.id in machine_ids and work == "drone" and _grounded(machine):
                risks.append(
                    f"{_label(machine.id, machine.name)} works on the ground: the lines are "
                    f"sized for a {_lower_first(MACHINE_CLASSES.drone.label)}."
                )
            if machine.id in machine_ids and machine.battery_pct < 30:
                risks.append(
                    f"{_label(machine.id, machine.name)} is at {machine.battery_pct}% battery."
                )
            if machine.id in machine_ids and machine.status == "attention":
                risks.append(
                    f"{_label(machine.id, machine.name)} needs attention before it can run."
                )
        for plan in request.existing_plans:
            overlap = [z for z in plan.zone_ids if z in zone_ids]
            if overlap:
                risks.append(f"“{plan.title}” already covers {', '.join(overlap)}.")
        questions: list[str] = []
        if not zone_ids:
            questions.append("Which zones should this plan cover? None matched the goal.")
        if not machine_ids and no_flyer:
            questions.append(
                "Which drone flies this? No machine in this fleet flies, so the work is sized "
                f"for a {_lower_first(MACHINE_CLASSES.drone.label)} and has no crew yet."
            )
        elif not machine_ids:
            questions.append("No machines are assigned to this project yet.")
        ongoing = cadence != "once"
        # A deadline answer caps the schedule: when the work needs longer, say so as a risk.
        deadline_days = _answer_number(answers, "deadline")
        if deadline_days is not None and not ongoing and days > deadline_days:
            needed = math.ceil(hours / (deadline_days * RULES_HOURS_PER_DAY)) if hours else 1
            risks.append(
                f"{days} days of work do not fit the {int(deadline_days)}-day deadline: it needs "
                f"about {needed} machines, or a later date."
            )
        clarifications = self._clarifications(
            request, text, zone_ids, machine_ids, cadence, kind, answers, work
        )
        assumptions = [
            *dict.fromkeys(rate_by_zone[z].note for z in rate_by_zone if z not in covered),
            *dict.fromkeys(rated_notes),
            f"{RULES_HOURS_PER_DAY} working hours per machine per day, no weather days.",
        ]
        names = {z.id: z.name for z in request.zones}
        if coverage:
            assumptions.append(_path_assumption(coverage, names, cadence, no_flyer=no_flyer))
        assumptions.extend(budget.notes(zone_ids, set(covered), names))
        if kind == "scan":
            assumptions.append(
                "Only capture counts as machine time; reconstruction runs on a workstation or "
                "in the cloud."
            )
            assumptions.append("Clear, even light and wind under 10 m/s on capture days.")
        else:
            assumptions.append(
                "Zones run in parallel, one crew each; a crew with two zones does them in turn."
            )
        return PlanDraft(
            title=_title(request.goal),
            objective=request.goal.strip(),
            zone_ids=zone_ids,
            machine_ids=machine_ids,
            cadence=cadence,
            start_date=today,
            end_date=None if ongoing else today + timedelta(days=days),
            estimates=PlanEstimates(
                acres=round(acres, 1),
                # Outline-sized runs can be minutes long (a fence check): keep two places.
                machine_hours=round(hours, 2 if coverage else 1),
                calendar_days=days,
                path_m=round(sum(c.length_m for c in coverage), 1) if coverage else None,
            ),
            steps=steps,
            assumptions=assumptions,
            risks=risks,
            questions=questions,
            clarifications=clarifications,
            source="rules",
            model=None,
            note="Rule-based draft: no model is configured (set ANTHROPIC_API_KEY).",
            coverage=coverage,
        )

    @staticmethod
    def _clarifications(
        request: PlanDraftRequest,
        text: str,
        zone_ids: list[str],
        machine_ids: list[str],
        cadence: str,
        kind: TaskKind,
        answers: dict[str, AnswerValue],
        work: MachineClassId = "drone",
    ) -> list[Clarification]:
        """What the agent asks before approval, each answered with a chip or a slider; a
        question is dropped once its answer arrives or the goal already settles it. The
        console asks them one at a time, in this order."""
        out: list[Clarification] = []
        lower = text.lower()
        survey = kind != "treat"
        drawn = [z for z in zone_ids if z.startswith("A-")]
        if drawn and "area" not in answers:
            out.append(
                Clarification(
                    id="area",
                    question=f"Is {drawn[0]} the right ground, or should I find it for you?",
                    kind="area",
                    options=[
                        _choice("keep", "Keep as drawn"),
                        _choice("edit", "Adjust its corners on the map"),
                        _choice("water", "Water and shoreline in view"),
                        _choice("farmland", "Fields in view"),
                        _choice("wood", "Woodland and scrub in view"),
                        _choice("draw", "I'll draw it"),
                    ],
                    default="keep",
                    why="A view rectangle is a guess at the ground; features from the map fit it.",
                )
            )
        if cadence == "once" and "deadline" not in answers and not re.search(DEADLINE_WORDS, lower):
            out.append(
                Clarification(
                    id="deadline",
                    question="When should this be done?",
                    kind="range",
                    min=1,
                    max=90,
                    step=1,
                    unit="days",
                    default=14,
                    why="Sets the end date and shows whether the crew can make it.",
                )
            )
        if (
            cadence == "once"
            and "cadence" not in answers
            and not re.search(r"\b(once|one-off|single)\b", lower)
            and kind == "survey"
        ):
            out.append(
                Clarification(
                    id="cadence",
                    question="Repeat this?",
                    kind="choice",
                    options=[
                        _choice("once", "Once"),
                        _choice("weekly", "Weekly"),
                        _choice("monthly", "Monthly"),
                    ],
                    default="once",
                    why="Surveys are often recurring; a recurring plan has no end date.",
                )
            )
        if kind == "scan" and "output" not in answers:
            out.append(
                Clarification(
                    id="output",
                    question="What should the scan produce?",
                    kind="choice",
                    options=[
                        _choice("mesh", "Textured mesh"),
                        _choice("splat", "Gaussian splat"),
                        _choice("pointcloud", "Point cloud"),
                        _choice("ortho", "Orthomosaic and elevation"),
                    ],
                    default="mesh",
                    why="Meshes and splats need oblique views; an orthomosaic flies nadir only.",
                )
            )
        if kind == "scan" and "resolution" not in answers:
            out.append(
                Clarification(
                    id="resolution",
                    question="How fine should the scan be?",
                    kind="choice",
                    options=[
                        _choice("1", "1 cm per pixel"),
                        _choice("2", "2 cm per pixel"),
                        _choice("5", "5 cm per pixel"),
                    ],
                    default="2",
                    why="1 cm flies at about 35 m and takes three times the hours of 2 cm.",
                )
            )
        if kind == "scan" and "views" not in answers:
            out.append(
                Clarification(
                    id="views",
                    question="Straight down only, or full 3D?",
                    kind="choice",
                    options=[
                        _choice("nadir", "Nadir only (flat terrain, maps)"),
                        _choice("oblique", "Nadir + obliques (full 3D)"),
                    ],
                    default="oblique",
                    why="Obliques double the flying but are what makes walls, trees and slopes "
                    "reconstruct.",
                )
            )
        if kind == "scan" and "gcp" not in answers:
            out.append(
                Clarification(
                    id="gcp",
                    question="Ground control markers?",
                    kind="choice",
                    options=[
                        _choice("yes", "Yes, place markers"),
                        _choice("no", "No, GPS tags only"),
                    ],
                    default="no",
                    why="Markers register the model to a few centimetres; GPS tags alone drift a "
                    "metre or two.",
                )
            )
        # Detail changes how a survey is flown; a ground rover covers the same path at any.
        if kind == "survey" and work == "drone" and "resolution" not in answers:
            out.append(
                Clarification(
                    id="resolution",
                    question="How much detail?",
                    kind="choice",
                    options=[
                        _choice("2", "2 cm per pixel"),
                        _choice("5", "5 cm per pixel"),
                        _choice("10", "10 cm per pixel"),
                    ],
                    default="5",
                    why="Finer detail flies lower and slower: 2 cm takes twice the hours of 5 cm.",
                )
            )
        if not survey and zone_ids and "passes" not in answers:
            out.append(
                Clarification(
                    id="passes",
                    question="One pass, or a follow-up pass?",
                    kind="choice",
                    options=[_choice("one", "Single pass"), _choice("two", "Two passes")],
                    default="one",
                    why="A second pass doubles the machine-hours and catches regrowth.",
                )
            )
        nouns = "machines?|mowers?|robots?|tractors?|units?|drones?"
        # No count to ask for when nothing in the fleet may fly the lines.
        if (
            len(request.machines) > 1
            and not (work == "drone" and _no_flyer(request.machines))
            and "crew" not in answers
            and _requested_count(text, nouns) is None
            and not _mentioned(text, [(m.id, m.name) for m in request.machines])
        ):
            idle = sum(1 for m in request.machines if m.status == "idle")
            out.append(
                Clarification(
                    id="crew",
                    question="How many machines?",
                    kind="choice",
                    options=[
                        _choice("1", "1"),
                        _choice("2", "2"),
                        _choice("3", "3"),
                        _choice("all", f"All idle ({idle})"),
                    ],
                    default=str(min(2, len(machine_ids)) or 1),
                    why="More machines finish sooner; each needs its own zone or a split.",
                )
            )
        if kind == "scan":
            # What the scan is for comes before when it is due.
            order = ["area", "output", "resolution", "views", "gcp", "deadline", "crew"]
            out.sort(key=lambda c: order.index(c.id) if c.id in order else len(order))
        return out[:6]

    @staticmethod
    def _zones(request: PlanDraftRequest, text: str) -> list[str]:
        candidates = [(z.id, z.name) for z in request.zones]
        excluded = _excluded(text, candidates)
        mentioned = [z for z in _mentioned(text, candidates) if z not in excluded]
        chosen = list(dict.fromkeys([*request.preferred_zone_ids, *mentioned]))
        chosen = [
            z for z in chosen if z not in excluded and any(zone.id == z for zone in request.zones)
        ]
        if not chosen:
            pending = [
                z.id
                for z in request.zones
                if not z.treated and z.progress_pct < 100 and z.id not in excluded
            ]
            chosen = pending[:RULES_MAX_ZONES]
        return chosen

    @staticmethod
    def _machines(request: PlanDraftRequest, text: str) -> list[str]:
        candidates = [(m.id, m.name) for m in request.machines]
        excluded = _excluded(text, candidates)
        mentioned = [m for m in _mentioned(text, candidates) if m not in excluded]
        nouns = "machines?|mowers?|robots?|tractors?|units?|drones?"
        # A count in the refinement ("use three machines") overrides one in the goal.
        wanted = _requested_count(request.refinement or "", nouns) or _requested_count(text, nouns)
        asked = wanted is not None
        crew = _answer_text(request.answers, "crew")
        if crew == "all":
            wanted = len(request.machines)
        elif crew and crew.isdecimal():
            wanted = int(crew)
        chosen = list(dict.fromkeys([*request.preferred_machine_ids, *mentioned]))
        chosen = [
            m
            for m in chosen
            if m not in excluded and any(machine.id == m for machine in request.machines)
        ]
        if chosen and (wanted is None or len(chosen) >= wanted):
            return chosen
        asked = asked or crew is not None
        wanted = wanted or min(2, len(request.machines))
        order = {"idle": 0, "working": 1, "attention": 2}
        today = _today(request)
        # A rough window: nothing is scheduled yet, so "busy in the next two weeks" is the test.
        booked = _busy_machines(request, today, today + timedelta(days=14))
        # Machines that suit the work first (mowers to mow), then free, idle and charged ones.
        # Flight lines go only to machines that may fly: never to a mower, drill or scout rover.
        machine_class = _work_class(_task_kind(text), text, request.machines)
        ranked = sorted(
            (m for m in request.machines if machine_class != "drone" or not _grounded(m)),
            key=lambda m: (
                not _fits(m, machine_class),
                m.id in booked,
                order.get(m.status, 1),
                -m.battery_pct,
            ),
        )
        # With no count asked for, the default crew is the machines that suit the work
        # (the one seed drill drills alone rather than with a scout beside it).
        suited = sum(1 for m in ranked if m.id not in excluded and _fits(m, machine_class))
        if not asked and suited:
            wanted = min(wanted, suited)
        for machine in ranked:
            if len(chosen) >= wanted:
                break
            if machine.id not in chosen and machine.id not in excluded:
                chosen.append(machine.id)
        return chosen


class ModelPlanDraft(BaseModel):
    """What Claude returns: plain fields only, so the structured-output schema stays simple."""

    title: str
    objective: str
    zone_ids: list[str]
    machine_ids: list[str]
    cadence: Literal["once", "daily", "weekly", "monthly", "seasonal"]
    start_date: str = Field(description="ISO date, YYYY-MM-DD")
    end_date: str | None = Field(description="ISO date or null when the plan is ongoing")
    estimated_acres: float
    estimated_machine_hours: float
    estimated_calendar_days: int
    steps: list[ModelPlanStep]
    assumptions: list[str] = Field(
        description="What the estimate rests on: rates, hours per day, weather, access"
    )
    risks: list[str]
    questions: list[str]
    clarifications: list[ModelClarification] = Field(
        description="At most 3 questions whose answers change the plan materially, each "
        "answered with a choice or a slider, never free text. Omit any the answers already cover."
    )


class ModelClarificationOption(BaseModel):
    value: str
    label: str


class ModelClarification(BaseModel):
    id: str = Field(description="Short stable key, e.g. deadline, crew, resolution")
    question: str
    kind: Literal["choice", "range"]
    options: list[ModelClarificationOption] = Field(description="For choice: 2-6 options")
    min: float | None = Field(description="For range")
    max: float | None = Field(description="For range")
    step: float | None = Field(description="For range")
    unit: str | None = Field(description="For range, e.g. days")
    default: str | None = Field(description="The option value or number you would pick")
    why: str = Field(description="One sentence on why the answer matters")


class ModelPlanStep(BaseModel):
    title: str
    detail: str
    machine_ids: list[str]
    zone_id: str | None
    when: str = Field(description="Short human label, e.g. 'Day 2-4' or 'Thu 06:00'")
    start_day: int = Field(description="Offset from the plan start in whole days, 0 = first day")
    days: int = Field(description="Duration in whole days, at least 1")


ModelClarification.model_rebuild()
ModelPlanDraft.model_rebuild()

SYSTEM_PROMPT = """You are the mission planner for a fleet of autonomous land-management \
robots. The operator states a goal; you turn it into one concrete plan for the machines and \
zones of the project you are given.

Use only zone ids and machine ids that exist in the project context. Prefer the zones and \
machines the operator named or pre-selected. Prefer idle machines over working ones, never \
schedule a machine another plan already books in the same days (existingPlans.busy) unless \
the operator named it, and never schedule a machine that needs attention without listing that \
as a risk. Use the learned rates (rates, per task family) for estimates when one matches the \
zone's task; otherwise state the rate you assumed. Keep steps concrete, ordered and true \
to the kind of work: for a treatment (mow, clear, spray) a survey pass, treatment per zone \
with the machines assigned, and a verification pass; for a survey or inspection a survey \
plan, a survey per zone and a review; for a 3D scan or capture (photogrammetry, splat, \
mesh, lidar) a capture plan (height, overlap, obliques), optional ground control, a capture \
per zone, reconstruction (compute, not machine time) and registration and QA. Never write \
"treat" steps for a scan or survey. Give estimates from the zone acreage and a realistic \
rate for the task, and list every rate and window you assumed under assumptions. Schedule each step with start_day \
(offset from the plan start) and days (duration) so the steps form a timeline per machine; two \
steps that share a machine must not overlap. Ask a question only when the goal cannot be \
planned without the answer; otherwise make the reasonable choice and note it under risks. \
Put questions whose answer changes the plan materially (deadline, detail level, passes, crew \
size, cadence) in clarifications as structured choices or ranges, at most three, and never ask \
one the operator's answers already cover; apply every answer you are given. \
When coverage is given for a zone, base machine-hours on its path length and stated speeds \
and cite it under assumptions; unmeasured names outlined zones to size from their acres. \
Dates are ISO (YYYY-MM-DD); end_date is null when the plan repeats on a cadence."""


class ClaudePlanner:
    def __init__(self, settings: Settings, client: anthropic.Anthropic | None = None) -> None:
        self._settings = settings
        if client is None:
            import anthropic  # deferred: see the TYPE_CHECKING import at the top

            client = anthropic.Anthropic(api_key=settings.anthropic_api_key, timeout=120.0)
        self._client = client

    def status(self) -> PlannerStatus:
        return PlannerStatus(
            configured=True, provider="claude", model=self._settings.anthropic_model
        )

    def draft(self, request: PlanDraftRequest) -> PlanDraft:
        import anthropic  # for its exception types; already loaded once a client exists

        # Outlines never go to the model: zone names, acres and the measured paths do.
        context = request.model_dump(
            mode="json",
            by_alias=True,
            exclude={"goal": True, "refinement": True, "zones": {"__all__": {"geometry"}}},
        )
        context["today"] = _today(request).isoformat()
        text = request.goal if not request.refinement else f"{request.goal}\n{request.refinement}"
        outlined = [z.id for z in request.zones if z.geometry is not None]
        scoped = [
            z for z in dict.fromkeys(request.preferred_zone_ids) if z in outlined
        ] or outlined[:SIZED_ZONES_MAX]
        budget = SizingBudget()
        coverage = size_zones(request, scoped, _task_kind(text), request.answers, budget=budget)
        context["coverage"] = [c.model_dump(mode="json", by_alias=True) for c in coverage]
        names = {z.id: z.name for z in request.zones}
        unmeasured = budget.notes(scoped, {c.zone_id for c in coverage}, names)
        if unmeasured:
            context["unmeasured"] = unmeasured
        parts = [
            f"Project context (JSON):\n{json.dumps(context, indent=1)}",
            f"Operator goal: {request.goal.strip()}",
        ]
        if request.refinement:
            parts.append(
                f"The operator reviewed the previous draft and asks: {request.refinement.strip()}"
            )
        if request.answers:
            parts.append(
                f"Operator answers to your clarifications (JSON): {json.dumps(request.answers)}"
            )
        try:
            response = self._client.messages.parse(
                model=self._settings.anthropic_model,
                max_tokens=16000,
                output_config={"effort": "medium"},
                system=SYSTEM_PROMPT,
                messages=[{"role": "user", "content": "\n\n".join(parts)}],
                output_format=ModelPlanDraft,
            )
        except anthropic.AuthenticationError as exc:
            raise PlannerError(503, "The planning model rejected the configured API key.") from exc
        except anthropic.RateLimitError as exc:
            raise PlannerError(
                429, "The planning model is rate-limited; try again shortly."
            ) from exc
        except anthropic.APIStatusError as exc:
            raise PlannerError(
                502, f"The planning model returned an error ({exc.status_code})."
            ) from exc
        except anthropic.APIConnectionError as exc:
            raise PlannerError(502, "The planning model could not be reached.") from exc
        except ValidationError as exc:
            # Cut off or schema_enforcement_failed: a 200 whose text is not the schema's JSON.
            raise PlannerError(502, "The planning model returned no usable plan.") from exc
        if response.stop_reason == "refusal":
            raise PlannerError(422, "The planning model declined this goal.")
        parsed = response.parsed_output if response.stop_reason == "end_turn" else None
        if parsed is None:
            raise PlannerError(502, "The planning model returned no plan.")
        return self._to_draft(parsed, request, budget)

    def _to_draft(
        self,
        parsed: ModelPlanDraft,
        request: PlanDraftRequest,
        budget: SizingBudget | None = None,
    ) -> PlanDraft:
        zone_ids = {z.id for z in request.zones}
        machine_ids = {m.id for m in request.machines}
        today = _today(request)
        scoped = [z for z in dict.fromkeys(parsed.zone_ids) if z in zone_ids]
        # The server's own measurement rides along with the model's numbers: acres become the
        # outlines' geodesic area when every zone in scope has one, and the path is reported.
        # The model's machine-hours stand; the card shows both.
        text = request.goal if not request.refinement else f"{request.goal}\n{request.refinement}"
        crew = [m for m in parsed.machine_ids if m in machine_ids]
        budget = budget or SizingBudget()
        coverage = size_zones(request, scoped, _task_kind(text), request.answers, crew, budget)
        names = {z.id: z.name for z in request.zones}
        unmeasured = budget.notes(scoped, {c.zone_id for c in coverage}, names)
        areas = [c.area_m2 for c in coverage if c.kind == "area" and c.area_m2]
        acres = (
            round(sum(areas) / ACRE_M2, 1)
            if scoped and len(areas) == len(scoped)
            else max(0.0, parsed.estimated_acres)
        )
        body = PlanDraftBody(
            title=parsed.title,
            objective=parsed.objective,
            zone_ids=scoped,
            machine_ids=crew,
            cadence=parsed.cadence,
            start_date=_parse_date(parsed.start_date, today),
            end_date=_parse_date(parsed.end_date, None) if parsed.end_date else None,
            estimates=PlanEstimates(
                acres=acres,
                machine_hours=max(0.0, parsed.estimated_machine_hours),
                calendar_days=max(0, parsed.estimated_calendar_days),
                path_m=round(sum(c.length_m for c in coverage), 1) if coverage else None,
            ),
            steps=[
                PlanStep(
                    title=step.title,
                    detail=step.detail,
                    machine_ids=[m for m in step.machine_ids if m in machine_ids],
                    zone_id=step.zone_id if step.zone_id in zone_ids else None,
                    when=step.when,
                    start_day=max(0, step.start_day),
                    days=max(0, step.days),
                )
                for step in parsed.steps
            ],
            assumptions=[*parsed.assumptions, *unmeasured],
            risks=parsed.risks,
            questions=parsed.questions,
            clarifications=[
                Clarification(
                    id=c.id,
                    question=c.question,
                    kind=c.kind,
                    options=[ClarificationOption(value=o.value, label=o.label) for o in c.options],
                    min=c.min,
                    max=c.max,
                    step=c.step,
                    unit=c.unit,
                    default=c.default,
                    why=c.why,
                )
                for c in parsed.clarifications
                if c.id not in request.answers
            ][:3],
            coverage=coverage,
        )
        return PlanDraft(
            **body.model_dump(),
            source="claude",
            model=self._settings.anthropic_model,
            note=f"Drafted by Claude ({self._settings.anthropic_model}). Review before approving.",
        )


def _parse_date(value: str, fallback: date | None) -> date:
    try:
        return date.fromisoformat(value.strip()[:10])
    except ValueError:
        if fallback is None:
            raise
        return fallback


def build_planner(settings: Settings | None = None) -> Planner:
    settings = settings or get_settings()
    if settings.anthropic_api_key:
        return ClaudePlanner(settings)
    return RulesPlanner()
