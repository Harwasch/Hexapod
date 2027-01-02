"""Postflight diagnostics. These files cannot affect a decision or a subsequent frame."""

import itertools
import math
from collections import Counter, defaultdict
from pathlib import Path

import position_notice
from evidence import fmt

LATTICE = {
    tuple(round(x / math.hypot(*v), 10) for x in v)
    for v in itertools.product((-1, 0, 1), repeat=3)
    if any(v)
}
DISTANCES = (0.1, 0.25, 0.5)
CONDITIONS = (
    "no proved air",
    "clearance against error",
    "visual brake",
    "FC brake",
    "brake outside envelope",
    "hover place not proved free",
    "visual direction",
    "FC direction",
    "stale by time",
    "waiting after loss",
    "landing latched",
    "heading mismatch",
    "missing telemetry",
    "other stale",
    "other blocked",
)


def refusals(data):
    result = []
    for n, row in enumerate(data):
        detail = row.get("refusal")
        if n != row["n"] or (detail is not None) != (
            row["cause"] in ("guard", "clearance")
        ):
            raise ValueError(f"Refusal mismatch at picture {n}")
        if detail is None:
            continue
        if (
            not row["fix"]["lock"]
            or not detail["conditions"]
            or not math.isfinite(detail["age"])
        ):
            raise ValueError("Invalid refusal evidence")
        for s in detail["sweeps"]:
            if not 0 <= s["proved"] <= s["limit"] < math.inf:
                raise ValueError("Invalid sweep")
        option = detail.get("options")
        if option:
            size = len(option["rays"])
            if size < 26 or any(
                not math.isclose(math.hypot(*v), 1, abs_tol=1e-10)
                for v in option["rays"]
            ):
                raise ValueError("Incomplete direction set")
            if {tuple(round(x, 10) for x in v) for v in option["rays"][:26]} != LATTICE:
                raise ValueError("Missing lattice direction")
            for k in ("starts", "full", "spatial"):
                probes = option[k]
                if len(probes) != len(DISTANCES) or any(
                    len(p) != len(set(p)) or any(i not in range(size) for i in p)
                    for p in probes
                ):
                    raise ValueError("Invalid counterfactual")
            if any(
                not set(b) <= set(a)
                for a, b in zip(option["starts"], option["full"], strict=True)
            ):
                raise ValueError("Full speed without a permitted start")
            if (
                detail["owner"] == "request"
                and not any(option["starts"])
                and row["reason"] == "blocked"
            ):
                raise ValueError("Request attribution without a move")
        result.append(row)
    return result


def air_summary(data):
    air = [
        r["air"]
        for r in data
        if "air" in r and r.get("fix", {}).get("lock") and r["flight"] == "flying"
    ]
    if not air:
        return {}
    for a in air:
        for cells, free, spin, kept in zip(
            a["cells"], a["open"], a["spin"], a["retained"], strict=True
        ):
            if not (
                0 <= kept <= min(free, spin) <= max(free, spin) <= cells
                and free + spin - kept <= cells
            ):
                raise ValueError("Impossible spin attribution")
    stats = {}
    for i, name in enumerate(("Front", "Right", "Behind", "Left")):

        def total(k, sector=i):
            return sum(a[k][sector] for a in air)

        current = total("open")
        spin = total("spin")
        kept = total("retained")
        scale = 0.16**3 / len(air)
        stats[name] = (
            f"{current * scale:.3f} / {total('cells') * scale:.3f} m³ · {kept * scale:.3f} spin · {(current - kept) * scale:.3f} new · {(spin - kept) * scale:.3f} lost"
        )
    return stats


def breakdown(data):
    rejected = refusals(data)
    depths = [r["depth"] for r in data if "depth" in r]
    options = [r["refusal"]["options"] for r in rejected if "options" in r["refusal"]]

    def toward(row):
        o = row["refusal"].get("options")
        if not o:
            return False
        return any(
            sum(a * b for a, b in zip(o["rays"][j], row["velocity"], strict=True)) > 0
            for starts in o["starts"]
            for j in starts
        )

    result = {
        "Locked refusals": fmt(len(rejected), len(data)),
        "Previous other / clearance": f"{sum(r['cause'] == 'guard' for r in rejected)} / {sum(r['cause'] == 'clearance' for r in rejected)}",
        "Depth · arrived / integrated": f"{len(depths)} / {sum(d['integrated'] for d in depths)}",
        "Depth · unstamped in / out": f"{sum('originalBound' not in d for d in depths)} / {sum('bound' not in d for d in depths)}",
        "Depth · positive ranges": str(sum(d["samples"] for d in depths)),
        "Move tests · flying refusals": str(len(options)),
        "At least one permitted start": str(sum(any(o["starts"]) for o in options)),
        "Starts on lattice alone": str(
            sum(any(i < 26 for starts in o["starts"] for i in starts) for o in options)
        ),
        "Starts toward requested motion": str(sum(map(toward, rejected))),
        "No start despite mapped air": str(
            sum(not any(o["starts"]) and any(o["spatial"]) for o in options)
        ),
        "No start, no mapped 0.1 m": str(
            sum(not any(o["starts"]) and not any(o["spatial"]) for o in options)
        ),
        "Incompatible velocity directions": str(sum(o["conflicts"] for o in options)),
        "Hover permitted": str(sum(o["hover"] for o in options)),
    }
    for i, distance in enumerate(DISTANCES):
        result[f"{distance:g} m · map / start / full"] = " / ".join(
            str(sum(bool(o[k][i]) for o in options))
            for k in ("spatial", "starts", "full")
        )
    for owner in ("request", "map", "timing", "guard"):
        result[f"Cause · {owner}"] = str(
            sum(r["refusal"]["owner"] == owner for r in rejected)
        )
    result.update(air_summary(data))
    plain = Counter(r["refusal"]["conditions"][0] for r in rejected)
    for condition in dict.fromkeys((*CONDITIONS, *plain)):
        result[condition] = fmt(plain[condition], len(rejected)) if rejected else "—"
    for cause, name in (("guard", "Other"), ("clearance", "Clearance")):
        counts = Counter(
            reason
            for r in rejected
            if r["cause"] == cause
            for reason in r["refusal"]["conditions"]
        )
        for reason in sorted(counts):
            result[f"{name} · {reason} (including overlaps)"] = str(counts[reason])
    return result


def grouped(data):
    groups = defaultdict(list)
    for row in refusals(data):
        f = row["refusal"]
        groups[(f["conditions"][0], f["owner"], f["request"])].append(row)
    return groups


def compare_table(a, b):
    details = [breakdown(data) for data in (a, b)]
    groups = [grouped(data) for data in (a, b)]
    lines = [
        "",
        "### Refusals · real FlightGuardCore",
        "",
        "Count · share of refusals · seconds. Map, start and full count pictures with at least one qualifying direction. Sector means give current / sampled volume, retained spin, new and lost air.",
        "",
        "| Evidence | Before | After |",
        "|---|---:|---:|",
    ]
    for key in dict.fromkeys([*details[0], *details[1]]):
        lines.append(
            f"| {key} | {details[0].get(key, '—')} | {details[1].get(key, '—')} |"
        )
    lines.extend(
        [
            "",
            "| First condition | Cause | Requested | Before | After |",
            "|---|---|---|---:|---:|",
        ]
    )
    for condition, owner, request in sorted(groups[0].keys() | groups[1].keys()):
        k = condition, owner, request
        lines.append(
            f"| {condition} | {owner} | {request} | {len(groups[0][k])} | {len(groups[1][k])} |"
        )
    if not any(groups):
        lines.append("| No locked refusals | — | — | 0 | 0 |")
    return lines


def vec(v):
    return "—" if v is None else " ".join(f"{n:+.3f}" for n in v)


def geometry(f):
    values = ["takeoff"] if f.get("launchRequested") else []
    if f.get("angle"):
        values.append(
            "angles "
            + " / ".join(f"{x:.3f}" if x is not None else "—" for x in f["angle"])
        )
    sweeps = f["sweeps"]
    if sweeps:
        test = next((s for s in sweeps if s["proved"] < s["limit"]), sweeps[0])
        values.append(
            f"half {vec(test['half'])}, proved {test['proved']:.5f}/{test['limit']:.5f}"
        )
    if f.get("altitudeError") is not None:
        values.append(f"height Δ {f['altitudeError']:.3f}")
    if f.get("yawError") is not None:
        values.append(f"yaw {f['yawError']:.3f}")
    values.append(f"age {f['age'] * 1000:.0f} ms")
    return ", ".join(values)


def report(folder: Path, data, image):
    totals = breakdown(data)
    selected = refusals(data)
    groups = defaultdict(list)
    for r in selected:
        f = r["refusal"]
        groups[
            tuple(f["conditions"]),
            f["owner"],
            f["request"],
            r["cause"],
            f["measured"]["flight"],
        ].append(r)
    lines = [
        "# Simulated · refusal audit",
        "",
        "Real DroneTracker, DroneExplorer and FlightGuardCore. Each row is one exposure evaluated at the guard tick. The audit uses copies of the pre-decision guard. A replay that changes the decision aborts the run. All distances are metres, rates m/s and angles radians. FC means the flight controller. The original clearance estimate is retained only for reconciliation.",
        "",
        "| Evidence | Result |",
        "|---|---:|",
        *(f"| {k} | {v} |" for k, v in totals.items()),
        "",
        "The first condition counts once per locked refusal. The table above divides locked refusals by all pictures and each condition by locked refusals. The joint table below preserves simultaneous failures. A move with a yaw correction can be both move and turn. A tilt means a changed gimbal target. Turn adjustments up to 0.1 rad/s allow translation. Larger turns require settling. Clearance means the body with tilt and buffer fits the requested probe but the full box with uncertainty, height discrepancy and drift fails. No proved air means even the smaller box failed.",
        "",
        "| Prior row | Flight | Conditions | Cause | Requested | Count | Share | Seconds |",
        "|---|---|---|---|---|---:|---:|---:|",
    ]
    for (why, owner, request, previous, state), group in sorted(
        groups.items(), key=lambda x: -len(x[1])
    ):
        n = len(group)
        lines.append(
            f"| {previous} | {state} | {', '.join(why)} | {owner} | {request} | {n} | {n / len(selected):.1%} | {n / 10:.1f} |"
        )
    lines.extend(
        [
            "",
            "## Interpreting the probes",
            "",
            "The map test uses the stationary body, tilt, buffer and age-dependent sweep error. Every flying refusal tests the 26 directions through voxel faces, edges and corners plus measured motion, their bisector and the request when distinct. At 0.1, 0.25 and 0.5 m we invert reaction plus braking distance to choose a requested speed. Lattice counts starts among the first 26 directions alone. Toward means positive projection on the requested translation. A start needs actual nonzero translation from a fresh copy of the same guard. Full means the entire requested speed survived capping. These are single-tick permissions, not predictions that a destination will be reached.",
            "",
            "The guard rejects every direction outside 0.1 rad of either measured velocity over 0.03 m/s. Those definite vetoes are counted without issuing redundant queries. At a separation over 0.2 rad no direction can satisfy both. We still query the map alone on those rays. Request means another direction could start. Map means the physical sweep lacked proof. Guard includes measured-motion conflicts even in open space. Timing includes the 0.2 s stable-lock wait. A guard cause does not imply an unsafe rule.",
            "",
            "Air sectors are 90° quadrants within 1.5 m horizontally and ±0.5 m vertically of the estimate, averaged over locked flying exposures. For the same voxel centres, spin counts air still open since initialization, new counts cells open only now, lost counts initial air now closed. Reobserving a cell does not prove new volume. The depth integration count uses the map's observation timestamp.",
            "",
            "## Examples",
            "",
            "First, middle and last pictures per condition combination, cause and request, or all if fewer. Each link opens the decoded image. The trace also records every spatial query, telemetry at evaluation, requested axes, measured velocities and indices into the tested rays. Sweep geometry shows the first short query or the first proved query if none were short.",
            "",
            "| Picture | Conditions | Cause | Request · phase | Position | Wish · yaw · pitch | Visual / FC rate | Geometry | Starts at each distance |",
            "|---|---|---|---|---|---|---|---|---:|",
        ]
    )
    for key, group in sorted(groups.items()):
        for i in sorted({0, len(group) // 2, len(group) - 1}):
            r = group[i]
            f = r["refusal"]
            proof = (
                " / ".join(str(len(v)) for v in f["options"]["starts"])
                if "options" in f
                else "—"
            )
            name = image(folder, r, "fix")
            lines.append(
                f"| [{r['n']}]({name}) | {', '.join(f['conditions'])} | {key[1]} | {key[2]} · {r['phase']} · {key[4]} · {key[3]} | {vec(f['position'])} | {vec(r['velocity'])} · {r['turn']:.3f} · {round(f['pitch'], 3) if 'pitch' in f else '—'} | {vec(f.get('visual'))} / {vec(f.get('controller'))} | {geometry(f)} | {proof} |"
            )
    (folder / "refusals.md").write_text(position_notice.markdown("\n".join(lines)) + "\n")
