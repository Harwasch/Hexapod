"""Read-only flight diagnostics. No result here goes back to the pilot."""

import argparse
import json
import math
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import position_notice
import doors
import exits
import wall_mode
from ends import registered


def number(x):
    if type(x) not in (float, int) or not math.isfinite(x):
        raise ValueError("Missing or invalid measurement")
    return x


def vector(p):
    if not isinstance(p, list) or len(p) != 3:
        raise ValueError("Missing XYZ")
    return [number(v) for v in p]


def optical_pitch(t):
    if "cameraPitch" in t:
        return math.degrees(number(t["cameraPitch"]))
    if "body" in t and "camera" in t:
        x, y, z, w = map(number, t["camera"]["rotation"])
        norm = x * x + y * y + z * z + w * w
        if not 0.999 <= norm <= 1.001:
            raise ValueError("Invalid camera rotation")
        return math.degrees(math.asin(max(-1, min(1, 2 * (w * x - y * z) / norm))))
    return None


def room_boundary(layout, seed):
    """World.swift at 70fe4e803. Home depth uses the second SplitMix64 draw."""
    if layout not in (1, 2, 3, 5, 6):
        return None
    mask = (1 << 64) - 1
    x = (seed + layout + 2 * 0x9E3779B97F4A7C15) & mask
    x = ((x ^ (x >> 30)) * 0xBF58476D1CE4E5B9) & mask
    x = ((x ^ (x >> 27)) * 0x94D049BB133111EB) & mask
    draw = ((x ^ (x >> 31)) >> 11) / 2**52 - 1
    return -([2.2, 3.2, 2.4, 2.0, 2.5, 2.6, 2.3, 3.1][layout] + 0.15 * draw)


def geometry(folder):
    # New flights log the actual room threshold. Historical home:N always
    # used layout 1 unless a recorded scene explicitly selected another.
    site = folder / "site.json"
    if site.exists():
        data = json.loads(site.read_text())
        z = data.get("thresholdZ")
        return data["layout"], None if z is None else number(z)
    scene = folder / "scene.json"
    if scene.exists():
        data = json.loads(scene.read_text())
        layout = data["layout"]
        return layout, room_boundary(layout, data["seed"])
    name, _, seed = folder.name.rpartition("-")
    if name in {"home", "doorway", "lowlight", "homes"} and seed.isdecimal():
        layout = int(seed) % 8 if name == "homes" else 1
        return layout, room_boundary(layout, int(seed))
    return None, None


def where(layout, edge, point):
    if layout is None or layout >= 8:
        return "other site"
    if edge is None:
        return "spin room"
    return "spin room" if point[2] >= edge else "next room"


def evidence(t, cause):
    """Recover only inequalities actually observable in a historical trace."""
    if cause in ("FC direction", "visual direction"):
        rate = t.get("controller" if cause.startswith("FC") else "visual")
        if rate is not None:
            v = vector(rate)
            speed = math.hypot(*v)
            if abs(number(t.get("turn", 0))) > 0.1 and t.get("phase") != "hover":
                return f"speed {speed:.3f} / 0.030 m/s"
            if speed and t.get("wish") is not None:
                wish = vector(t["wish"])
                if math.hypot(*wish):
                    axis = sum(
                        a * b for a, b in zip(wish, v, strict=True)
                    ) / math.hypot(*wish)
                    return f"along {axis:.5f} / {speed * math.cos(0.1):.5f} m/s"
    if cause == "speed limit" and t.get("speedLimit") is not None:
        return f"cap {number(t['speedLimit']):.3f} / 0 m/s"
    if (
        cause in ("clearance against error", "no proved air")
        and t.get("maxFree") is not None
    ):
        return f"max proved {number(t['maxFree']):.6f} / 0 m"
    return "not recorded"


def compare(item):
    if (
        type(item["i"]) is not int
        or not item.get("unit")
        or not item.get("measure")
        or "value" not in item
    ):
        raise ValueError("Incomplete veto measurement")
    value = number(item["value"])
    limit = item.get("limit")
    quantity = f"{value:.9g}"
    if limit is not None:
        quantity += f" / {number(limit):.9g}"
    result = f"{item['measure']} {quantity} {item['unit']}"
    if item["cause"] == "hover place not proved free":
        if value != 0 or limit != 0.001:
            raise ValueError("Missing zero hover measurement")
        hover = item.get("hover")
        if hover is not None:
            vector(hover.get("origin"))
            if not 0 < number(hover.get("size")) <= 1:
                raise ValueError("Invalid cell size")
            for why, cells in sorted(hover["cells"].items()):
                if not cells or any(
                    len(vector(k)) != 3 or any(type(n) is not int for n in k)
                    for k in cells
                ):
                    raise ValueError("Invalid hover cells")
                result += f", {why} {len(cells)}"
            if hover.get("boundary"):
                result += f", {hover['boundary']}"
    return result


def room_score(folder):
    outcome = folder / "outcome.json"
    if not outcome.exists():
        return None
    data = json.loads(outcome.read_text())
    if not (room := data.get("room")):
        return None
    # The polygon area share and the fraction of centre samples can
    # differ along a wall. Never derive one coverage from the other.
    if (
        type(room.get("cells")) is not int
        or type(room.get("homeCells")) is not int
        or not 0 < room["cells"] <= room["homeCells"]
        or not 0 < number(room["homeShare"]) <= 1
        or not 0 <= number(data["close"]) <= number(data["coarse"]) <= 1
        or not 0 <= number(room["close"]) <= number(room["coarse"]) <= 1
        or not 0
        <= number(room["closeCeiling"])
        <= number(room["coarseCeiling"])
        <= number(room["visible"])
        <= 1
    ):
        raise ValueError("Invalid room coverage")
    return {**room, "homeCoarse": data["coarse"], "homeClose": data["close"]}


def rows(path):
    with path.open() as f:
        for line in f:
            yield json.loads(line)


@dataclass
class Slip:
    profile: dict
    blowing: int = 0
    steering: int = 0
    land_after: float | None = None
    land_reason: str = "—"
    contact: bool = False
    unasked: float = 0
    unwished: float = 0
    touchdown: float | None = None
    launch: list | None = None
    previous: list | None = None
    neutral: list | None = None
    still: list | None = None
    airborne: bool = False

    def observe(self, t, point, airborne):
        # Tick i describes motion since i-1. The new sticks and wish at i
        # cannot be credited with the movement that has just finished.
        where = point[::2]
        if self.launch is None:
            self.launch = where
        delta = vector(t["movement"])
        rate = vector(t["draught"])
        speed = number(self.profile["speed"])
        if (
            not 0 < speed <= 0.45
            or rate[1] != 0
            or math.hypot(*rate) > speed + 1e-10
            or type(t["contact"]) is not bool
            or (self.contact and not t["contact"])
            or math.dist(
                delta,
                [p - q for p, q in zip(point, self.previous or point, strict=True)],
            )
            > 1e-9
        ):
            raise ValueError("Invalid simulated draught or movement")
        self.contact = t["contact"]
        self.previous = point
        if self.neutral is not None:
            self.unasked = max(self.unasked, math.dist(where, self.neutral))
        if self.still is not None:
            self.unwished = max(self.unwished, math.dist(where, self.still))
        if self.airborne and t["flight"] == "grounded":
            self.touchdown = math.dist(where, self.launch)
        self.airborne = airborne
        sticks = t["sticks"]
        horizontal = math.hypot(number(sticks["right"]), number(sticks["forward"]))
        motion = vector(t["wish"])[::2]
        self.neutral = None if horizontal else self.neutral or where
        self.still = None if any(motion) else self.still or where
        # Only flying accepts sticks. Use the output on this tick, even
        # when the explorer wished for a hover or motion was vetoed.
        if not t.get("descent", {}).get("applied", True):
            return
        if t["flight"] == "flying" and any(rate):
            self.blowing += 1
            self.steering += int(horizontal > 0)
        if (
            self.land_after is None
            and t["flight"] in ("takingOff", "flying")
            and t.get("action") in ("land", "forceLand")
            and t["time"] >= number(self.profile["start"])
        ):
            self.land_after = t["time"] - self.profile["start"]
            self.land_reason = t["reason"]

    def row(self, name):
        spec = self.profile
        kind = "steady"
        if "period" in spec:
            kind = f"sway {number(spec['period']):g} s"
        if "gust" in spec:
            kind = f"gust {number(spec['gust']):g} s"
        direction = f"{number(spec['degrees']):g}°" if "degrees" in spec else "wall"
        down = "—" if self.touchdown is None else f"{self.touchdown:.3f}"
        steering = (
            f"{self.steering}/{self.blowing} ({self.steering / self.blowing:.1%})"
            if self.blowing
            else "—"
        )
        delay = "—" if self.land_after is None else f"{self.land_after:.2f}"
        return (
            f"| [{name}]({name}/ticks.jsonl) | {kind} | {100 * spec['speed']:g} | {direction} | {number(spec['start']):g} "
            f"| {'yes' if self.contact else 'no'} | {self.unasked:.3f} | {self.unwished:.3f} | {down} "
            f"| {steering} | {delay} | {self.land_reason} |"
        )


@dataclass
class Diagnostics:
    spells: list = field(default_factory=list)
    returns: list = field(default_factory=list)
    withdrawals: Counter | None = None
    room: dict | None = None
    slip: Slip | None = None
    blocks: dict = field(default_factory=lambda: defaultdict(list))
    ground: dict = field(default_factory=lambda: defaultdict(int))
    required: bool = False
    owner: list = field(default_factory=list)
    crossings: int = 0
    doors: list = field(default_factory=list)
    violations: list = field(default_factory=list)


def landing_events(folder):
    """The first version of this log predates IDs and withdrawal reasons."""
    events = json.loads((folder / "landing.json").read_text())
    if not any("id" in event for event in events):
        return events
    serial = 0
    active = None
    for event in events:
        kind, key = event["kind"], event.get("id")
        if kind == "touchdown" and active is None:
            continue
        if type(key) is not int:
            raise ValueError("Missing landing question ID")
        if kind in ("ask", "renew"):
            if key != serial + 1 or (kind == "renew") != (active is not None):
                raise ValueError("Invalid landing question sequence")
            serial = active = key
        elif key != active:
            raise ValueError("Wrong landing question ID")
        elif kind in ("withdraw", "yes", "no"):
            if kind == "withdraw" and not event.get("reason"):
                raise ValueError("Missing landing withdrawal reason")
            active = None
        elif kind != "expired":
            raise ValueError("Unknown landing event")
    return events


def analyze(folder, *, required=False):
    result = Diagnostics(required=required, room=room_score(folder))
    if (folder / "draught.json").exists():
        result.slip = Slip(json.loads((folder / "draught.json").read_text()))
    if (folder / "landing.json").exists():
        result.withdrawals = Counter(
            event.get("reason", "unrecorded")
            for event in landing_events(folder)
            if event["kind"] == "withdraw"
        )
    layout, edge = geometry(folder)
    owner = (
        doors.Audit(folder, edge, result) if (folder / "owner.json").exists() else None
    )
    if owner and (
        type(layout) is not int
        or layout not in range(8)
        or (layout in (1, 2, 3, 5, 6)) != (edge is not None)
    ):
        raise ValueError("Missing or invalid room threshold")
    if owner is None and (folder / "doors.jsonl").exists():
        raise ValueError("Missing owner script")
    history = folder / "veto.jsonl"
    details = iter(rows(history)) if history.exists() else iter(())
    pending = next(details, None)
    active = None
    returning = False
    last_stamp = -math.inf
    first = None
    with (folder / "blocked.jsonl").open("w") as blocks:
        for i, t in enumerate(rows(folder / "ticks.jsonl")):
            survey = "body" in t and "i" not in t
            step = 0.1 if survey else 0.05
            index = t["n" if survey else "i"]
            now = number(t["time"])
            if first is None:
                first = now
                is_survey = survey
            if (
                type(index) is not int
                or index != i
                or now < 0
                or is_survey != survey
                or abs(now - first - step * i) > 1e-6
            ):
                raise ValueError("Missing or reordered flight tick")
            if survey:
                point = vector(t["body"]["position"])
                airborne = True
                lock = t.get("estimate") is not None
                pitch = (t.get("telemetry") or {}).get("gimbalPitch")
                stamp = now
            else:
                point = vector(t["truth"])
                airborne = t["flight"] in ("takingOff", "flying", "landing")
                if ("draught" in t) != (result.slip is not None):
                    raise ValueError("Missing draught settings or tick")
                if result.slip:
                    result.slip.observe(t, point, airborne)
                lock = t.get("lock")
                stamp = number(t.get("stamp", now))
                pitch = t.get("pitch")
                if type(lock) is not bool:
                    raise ValueError("Invalid lock")
                lock = lock and 0 <= now - stamp <= 0.5 and stamp >= last_stamp
                if active is not None:
                    lock = lock and stamp > last_stamp
            if pitch is not None:
                pitch = math.degrees(number(pitch))
            if active is not None:
                active["drift"] = max(
                    active["drift"], math.dist(point, active["origin"])
                )
                if not airborne or lock:
                    active["duration"] = now - active["start"]
                    active["found"] = airborne and lock
                    active = None
            if airborne and not lock and active is None:
                angle = optical_pitch(t)
                active = {
                    "start": now,
                    "pitch": angle if angle is not None else pitch,
                    "reportedPitch": pitch,
                    "optical": angle is not None,
                    "origin": point,
                    "room": "survey" if survey else where(layout, edge, point),
                    "drift": 0.0,
                    "found": False,
                }
                result.spells.append(active)
            if lock:
                last_stamp = stamp
            if active is not None:
                active["duration"] = now + step - active["start"]
            if survey:
                continue
            # The reason can persist after a regroup. The live flag marks
            # starts, even if the first wish is a hover or the reason repeats.
            counts = t.get("candidateCounts")
            if counts is not None and (
                not isinstance(counts, dict)
                or any(type(n) is not int or n < 0 for n in counts.values())
            ):
                raise ValueError("Invalid candidate counts")
            searched = t.get("candidateTime")
            if searched is not None and not 0 <= number(searched) <= now:
                raise ValueError("Invalid candidate time")
            active_return = t.get("returning", False)
            if type(active_return) is not bool:
                raise ValueError("Invalid return flag")
            if active_return and not returning:
                result.returns.append(
                    (i, now, t.get("returnReason") or "unrecorded", searched, counts)
                )
            returning = active_return
            if t.get("homeLegs") is not None:
                if t.get("n") is None or not lock or t.get("routeStamp") != stamp:
                    raise ValueError(f"Wrong return quote at tick {i}")
                result.ground["routes"] += 1
            if owner:
                owner.observe(t, point)
            if result.required or "mapOnly" in t:
                result.required = True
                if t.get("mapOnly") is not False:
                    raise ValueError(f"Required picture disconnected at tick {i}")
                result.ground["ticks"] += 1
                result.ground["carried"] += int(t.get("carriedProof") is True)
                if "viewTime" in t and not registered(t):
                    raise ValueError(f"Wrong landing proof at tick {i}")
                result.ground["views"] += int("viewTime" in t)
            if t.get("reason") != "blocked":
                continue
            cause = (t.get("causes") or ["unclassified"])[0]
            row = {
                "i": i,
                "time": now,
                "cause": cause,
                "request": t.get("request", "unknown"),
            }
            if pending is not None and pending["i"] == i:
                if pending["cause"] != cause:
                    raise ValueError("Wrong veto evidence")
                row["measurement"] = pending
                row["comparison"] = compare(pending)
                pending = next(details, None)
            elif history.exists():
                raise ValueError("Missing veto evidence")
            else:
                row["comparison"] = evidence(t, cause)
            print(json.dumps(dict(row, positionWarning=position_notice.WARNING), allow_nan=False), file=blocks)
            result.blocks[cause].append(row)
    if owner:
        owner.finish()
    if first is None or pending is not None:
        raise ValueError("Missing trace or unmatched veto")
    (folder / "losses.json").write_text(
        json.dumps(position_notice.records(result.spells), allow_nan=False, indent=2)
    )
    return result


def tables(results):
    draughts = [d.slip.row(name) for name, d in results.items() if d.slip]
    if draughts:
        draughts = [
            "### Residual draught · Simulated · real tracker",
            "",
            "| Flight | Profile | cm/s | Toward | Start s | Contact | Largest unasked m | No horizontal wish m | Landing from start m | Steering / windy ticks | Start to LAND s | Guard reason |",
            "|---|---|---:|---|---:|---|---:|---:|---:|---:|---:|---|",
            *draughts,
            "",
            "Largest unasked is peak horizontal displacement from the start of any continuous interval with neutral horizontal sticks, including braking. The next column uses the explorer’s wish instead. Landing distance requires actual touchdown.",
            "",
            "Steering counts nonzero right or forward sticks on flying ticks with nonzero draught. LAND uses the first applied land or forceLand command after the configured start, even after a gust ends. The reason is the guard’s decision on that tick.",
            "",
        ]
    spells = [
        "### Position losses · Simulated · real tracker",
        "",
        "| Flight | Count | Start s | Lost s | Room | X, Y, Z m | Pitch ° | Recovered after s | Farthest drift m |",
        "|---|---:|---:|---:|---|---|---:|---:|---:|",
    ]
    blocked = [
        "### Blocked ticks · first cause · most frequent first",
        "",
        "| Flight | First cause | Count | Example tick | Observed / limit |",
        "|---|---|---:|---:|---|",
    ]
    pad = [
        "### Return and landing inputs",
        "",
        "| Flight | Required ticks | Matched pictures | Carried proof ticks | Detour quotes |",
        "|---|---:|---:|---:|---:|",
    ]
    rooms = []
    returns = []
    withdrawn = []
    for name, d in results.items():
        for i, now, reason, searched, counts in d.returns:
            when = "—" if searched is None else f"{searched:.2f}"
            detail = ", ".join(f"{k} {n}" for k, n in sorted((counts or {}).items()))
            returns.append(
                f"| [{name}]({name}/ticks.jsonl) | {i} | {now:.2f} | {reason} | {when} | {detail or '—'} |"
            )
        if d.room:
            r = d.room
            rooms.append(
                f"| [{name}]({name}/outcome.json) | {r['scope']} | {r['homeShare']:.1%} | {r['homeCoarse']:.1%} | {r['homeClose']:.1%} | "
                f"{r['coarse']:.1%} | {r['close']:.1%} | {r['visible']:.1%} | {r['coarseCeiling']:.1%} | {r['closeCeiling']:.1%} |"
            )
        if d.withdrawals is not None:
            counts = ", ".join(f"{why} {n}" for why, n in d.withdrawals.most_common())
            withdrawn.append(
                f"| [{name}]({name}/landing.json) | {d.withdrawals.total()} | {counts or '—'} |"
            )
        if not d.spells:
            spells.append(f"| {name} | 0 | — | — | — | — | — | — | — |")
        for loss in d.spells:
            pitch = "—" if loss["pitch"] is None else f"{loss['pitch']:.1f}"
            if not loss["optical"] and loss["pitch"] is not None:
                pitch += " FC"
            recovered = f"{loss['duration']:.2f}" if loss["found"] else "no"
            xyz = ", ".join(f"{x:.2f}" for x in loss["origin"])
            spells.append(
                f"| [{name}]({name}/losses.json) | {len(d.spells)} | {loss['start']:.2f} | {loss['duration']:.2f} | {loss['room']} | {xyz} | {pitch} | {recovered} | {loss['drift']:.3f} |"
            )
        if not d.blocks and not name.startswith(("survey-", "straight-")):
            blocked.append(f"| {name} | — | 0 | — | — |")
        for cause, events in sorted(d.blocks.items(), key=lambda x: (-len(x[1]), x[0])):
            first = events[0]
            blocked.append(
                f"| [{name}]({name}/blocked.jsonl) | {cause} | {len(events)} | {first['i']} | {first['comparison']} |"
            )
        if d.required or d.ground.get("routes"):
            g = d.ground
            pad.append(
                f"| {name} | {g['ticks']} | {g['views']} | {g['carried']} | {g['routes']} |"
            )
    note = "Guarded loss is consecutive airborne time without a usable position at 20 Hz, including take-off and descent. Surveys count missing fixes at 10 Hz. Pitch is the true optical axis when recorded. FC marks a delayed gimbal reading instead. Room identifies the side of the launch room boundary at loss. Drift is maximum true 3D displacement from onset through recovery or the final observed point. Unrecovered durations end at touchdown or cutoff."
    if rooms:
        rooms = [
            "### Room coverage · Simulated · real tracker",
            "",
            "| Flight | Initial scope | Room area / home | Home coarse | Home detail | Room coarse | Room detail | Visible once | Coarse ceiling | Detail ceiling |",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
            *rooms,
            "",
            "Detail uses close. The last three columns estimate visibility from launch-connected, permitted positions on a 0.4 m grid using true geometry. The two ceilings require views at least 15° apart. Off-grid views can exceed these estimates.",
            "",
        ]
    if returns:
        returns = [
            "### Starts of return · Simulated",
            "",
            "| Flight | Tick | Aircraft s | Explorer reason | Last search s | Candidate counts |",
            "|---|---:|---:|---|---:|---|",
            *returns,
            "",
            "Each row marks entry into return. Counts describe the last station search. Cell counts subdivide other causes.",
            "",
        ]
    if withdrawn:
        withdrawn = [
            "### Landing question withdrawals",
            "",
            "| Flight | Withdrawn | Reasons |",
            "|---|---:|---|",
            *withdrawn,
            "",
        ]
    return [
        *draughts,
        *rooms,
        *doors.tables(results),
        *returns,
        *withdrawn,
        *spells,
        "",
        note,
        "",
        *blocked,
        "",
        "Each blocked tick counts once, including held wishes. Links give every observed comparison. Historical logs can lack the numeric probe.",
        "",
        *(pad + [""] if len(pad) > 4 else []),
    ]


def replay(out, *, enforce=False):
    folders = (
        [out]
        if (out / "ticks.jsonl").exists()
        else sorted(f.parent for f in out.glob("*/ticks.jsonl"))
    )
    if not folders:
        raise ValueError("No ticks.jsonl")
    results = {}
    good, bad = exits.split(folders)
    for folder in good:
        outcome = folder / "outcome.json"
        if (
            outcome.exists()
            and json.loads(outcome.read_text()).get("tracker", "DroneTracker")
            != "DroneTracker"
        ):
            raise ValueError("Expected real tracker")
        results[folder.name] = analyze(folder)
    text = wall_mode.label(
        "\n".join([*exits.tables(folders), *tables(results)]), wall_mode.common(folders)
    )
    if folders == [out]:
        text = text.replace(f"]({out.name}/", "](")
    (out / "losses.md").write_text(text)
    if enforce and (bad or any(d.violations for d in results.values())):
        print(text)
        raise SystemExit(1)
    return text


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    print(replay(parser.parse_args().out, enforce=True))
