"""Make the metre audit from a frozen set of Sortie logs."""

import json
import math
import subprocess
import sys
from pathlib import Path

import position_notice
from evidence import rows
from loss import FONT
from metre import (
    anchored,
    diff,
    measurements,
    norm,
    parts,
    passage_widths,
    percentile,
    prescribed,
    requirements,
    stop,
    truth,
)
from PIL import Image, ImageDraw, ImageFont

PROOFS = {
    "Yaw body": (
        "Body · full yaw",
        "Measure the physical swept hull with props and guards. BENCH has no dimensional test. Keep it through sticks and land.",
    ),
    "Tilt": (
        "Measured rotation",
        "Bound true roll and pitch under step inputs and wind in sticks and open-air.",
    ),
    "Buffer": (
        "Fixed assumption",
        "Keep the 8 cm margin. No BENCH test certifies reducing it.",
    ),
    "Capture": (
        "C · 3σ",
        "Lens calibration, independent marked loops in track and held-out doorway, repeated texture and low-light tails.",
    ),
    "Age · velocity": (
        "Estimate × measured age",
        "Hardware clock alignment and exposure timestamps in link and files. Validate velocity in sticks and track.",
    ),
    "Age · wind": (
        "Profile × measured age",
        "Residual after station keeping across link loss and wind. link-loss and open-air.",
    ),
    "Reaction · velocity": (
        "Estimated speed error × 350 ms",
        "Measure time to neutral, packet tail and velocity residuals in sticks, link, link-loss and track.",
    ),
    "Reaction · wind": (
        "Profile × 350 ms",
        "Keep through link-loss and open-air gust and stopping tests.",
    ),
    "Reaction age · velocity": (
        "Age repeated in reaction",
        "Prove non-overlapping ages on a common clock. link, files and link-loss.",
    ),
    "Reaction age · wind": (
        "Age repeated in reaction",
        "Prove the same time interval is already covered. link-loss and open-air.",
    ),
    "Cross · reaction": (
        "Measured transverse speed",
        "Require one reachable set covering asynchronous and off-axis drift. sticks and link-loss.",
    ),
    "Cross · braking": (
        "Measured speed, assumed brake",
        "Full off-axis stop envelope under reversal, load and wind. sticks and open-air.",
    ),
    "Height": (
        "Visual versus controller",
        "Tie pad, pressure and picture timestamps independently. land, track and slope.",
    ),
    "Heading": (
        "Assumed yaw and rate",
        "Bound yaw error and angular travel over the stop interval. sticks, track and link-loss.",
    ),
    "Braking · velocity": (
        "Speed error × braking time",
        "Measure velocity residuals and worst deceleration jointly. sticks and track.",
    ),
    "Braking · wind": (
        "Profile × braking time",
        "Measure wind and acceleration together through stopping. sticks and open-air.",
    ),
}


def pair(v, scale=100):
    vals = list(v)
    return (
        "—"
        if not vals
        else " / ".join(f"{percentile(vals, p) * scale:.2f}" for p in (0.5, 0.95))
    )


def component_table(batches):
    result = [
        "| Part | Source | Flight X, Z | Flight Y | Rise X, Z | Rise Y | Ascent X, Z | Ascent Y | Evidence needed |",
        "|---|---|---:|---:|---:|---:|---:|---:|---|",
    ]
    for label, (source, proof) in PROOFS.items():
        sizes = [
            pair(s["terms"][label][axis] for s in data)
            for data in batches
            for axis in (0, 1)
        ]
        result.append(f"| {label} | {source} | " + " | ".join(sizes) + f" | {proof} |")
    sizes = [pair(s["half"][axis] for s in data) for data in batches for axis in (0, 1)]
    result.append(
        "| **Total** | Recorded | "
        + " | ".join(sizes)
        + " | Independently reconstructed per query |"
    )
    return result


def chart(path, batches):
    colors = [
        "#3275AB",
        "#81BBE8",
        "#FAA75B",
        "#34B69F",
        "#F0D579",
        "#CC81C5",
        "#A5B4C3",
        "#9585DE",
    ]
    labels = [
        "Body + tilt",
        "Buffer",
        "Capture",
        "Speed error",
        "Wind",
        "Cross drift",
        "Height",
        "Heading",
    ]
    colors[2], colors[3] = colors[3], colors[2]
    lookup = [0, 0, 1, 2, 3, 4, 3, 4, 3, 4, 5, 5, 6, 7, 3, 4]
    canvas = Image.new("RGB", (1710, 1110), "#0D1B26")
    g = ImageDraw.Draw(canvas)

    def text(x, y, value, size=24, fill="#EDF4F8", anchor="lm"):
        g.text(
            (x, y),
            value,
            fill=fill,
            font=ImageFont.truetype(str(FONT), size),
            anchor=anchor,
        )

    text(68, 74, "FlightGuard    /    Half-width and half-height", 48)
    g.rounded_rectangle((1458, 43, 1640, 98), radius=26, fill="#173840")
    text(1549, 70, "Simulated", 26, "#6DD9C2", "mm")
    text(
        70,
        137,
        "Home 01     ·     DroneTracker     ·     centimetres     ·     first map query",
        27,
        "#ABC0CE",
    )
    for i, label in enumerate(labels):
        x = 70 + 395 * (i % 4)
        y = 211 + 46 * (i // 4)
        g.rounded_rectangle((x, y - 11, x + 24, y + 11), radius=5, fill=colors[i])
        text(x + 38, y, label)
    bar = []
    for j, (name, samples) in enumerate(
        zip(["Flying", "Launch", "Ascent"], batches, strict=True)
    ):
        for ax, axis in enumerate(["X, Z", "Y"]):
            ordered = sorted(samples, key=lambda s: s["half"][ax])
            for index, quantile in enumerate([0.5, 0.95]):
                item = ordered[math.ceil(len(ordered) * quantile) - 1]
                parts = [0.0] * 8
                for label, group in zip(PROOFS, lookup, strict=True):
                    parts[group] += 100 * item["terms"][label][ax]
                bar.append(
                    (
                        name if ax == index == 0 else "",
                        axis,
                        "P50" if index == 0 else "P95",
                        parts,
                    )
                )
    scale = math.ceil(max(sum(b[-1]) for b in bar) / 25) * 25
    x0 = 370
    length = 1160
    for i in range(0, scale + 1, 25):
        x = x0 + length * i / scale
        g.line((x, 336, x, 1016), fill="#294050", width=2)
        text(x, 310, str(i), 22, "#A6BDCF", "mm")
    for i, (name, axis, q, parts) in enumerate(bar):
        y = 371 + i * 53 + i // 4 * 25
        text(68, y, name, 28)
        text(202, y, axis, 23, "#A6BDCF")
        text(291, y, q, 22)
        x = x0
        for v, color in zip(parts, colors, strict=True):
            right = x + length * v / scale
            if right - x >= 0.5:
                g.rectangle((round(x), y - 16, round(right), y + 16), fill=color)
            x = right
        text(round(x) + 14, y, f"{sum(parts):.1f}", 24)
    text(
        68,
        1060,
        "Each bar uses one observed sweep at the indicated rank. Component percentiles are in the table.",
        22,
        "#A6BDCF",
    )
    canvas.save(path)


def stops(ticks):
    def active(t):
        return any(t["sticks"][k] != 0 for k in ("forward", "right", "up"))

    result = []
    censored = 0
    for i, t in enumerate(ticks):
        if (
            not i
            or active(t)
            or not active(ticks[i - 1])
            or t["telemetry"]["flight"] != "flying"
        ):
            continue
        speed = norm(t["truth"]["velocity"])
        if speed <= 0.03:
            continue
        age = t["now"] - min(t["stamp"], t["telemetry"]["receivedAt"])
        if not 0 <= age <= 0.5:
            continue
        peak = 0
        for u in ticks[i + 1 :]:
            peak = max(peak, norm(diff(u["truth"]["position"], t["truth"]["position"])))
            if norm(u["truth"]["velocity"]) <= 0.03:
                result.append(
                    (
                        peak,
                        stop(speed, 0.35 + age, t["profile"]["brake"]),
                        u["now"] - t["now"],
                    )
                )
                break
            if active(u) or u["telemetry"]["flight"] != "flying":
                break
        else:
            censored += 1
            continue
        if norm(u["truth"]["velocity"]) > 0.03:
            censored += 1
    return result, censored


def truth_table(series):
    lines = [
        "| Quantity · P50 / P95 | " + " | ".join(series) + " |",
        "|---|" + "---:|" * len(series),
    ]
    for k, label, scale in [
        ("delay", "Exposure to evaluation · ms", 1000),
        ("arrival", "Exposure to stamp · ms", 1000),
        ("age", "Guard age or replay equivalent · ms", 1000),
        ("lag", "True displacement in delay · cm", 100),
        ("cross", "Transverse displacement in delay · cm", 100),
        ("transverse", "True transverse speed · cm/s", 100),
        ("residual", "Delay displacement minus fused prediction · cm", 100),
        ("fcResidual", "Delay displacement minus controller prediction · cm", 100),
        ("tilt", "Estimated tilt above upright · deg", 180 / math.pi),
        ("bound", "Capture allowance · cm", 100),
        ("error", "True position error · cm", 100),
        ("speed", "Velocity allowance · cm/s", 100),
        ("velocity", "Fused versus truth at exposure · cm/s", 100),
        ("fcSpeed", "Controller versus truth at evaluation · cm/s", 100),
        ("wind", "Wind forcing only · cm/s", 100),
        ("heading", "True yaw error · deg", 180 / math.pi),
        ("heightAllowance", "Reported height discrepancy · cm", 100),
        ("height", "True vertical registration error · cm", 100),
        ("heightMotion", "Vertical displacement during delay · cm", 100),
        ("baro", "Reported versus true height at evaluation · cm", 100),
    ]:
        lines.append(
            "| "
            + label
            + " | "
            + " | ".join(
                pair((r[k] for r in v if k in r), scale) for v in series.values()
            )
            + " |"
        )
    lines.append(
        "| Stamp lag above 80 ms / locks | "
        + " | ".join(
            f"{sum(r['arrival'] > 0.08 + 1e-9 for r in v)} / {len(v)}"
            for v in series.values()
        )
        + " |"
    )
    lines.append(
        "| Locks over bound / locks | "
        + " | ".join(
            f"{sum(r['error'] > r['bound'] for r in v)} / {len(v)}"
            for v in series.values()
        )
        + " |"
    )
    return lines


def widths(root, pictures):
    tests = requirements(pictures)
    frames, fixed, doorway = passage_widths(
        root / "doorway-path", pictures[0][0]["profile"]
    )
    tests.extend(doorway)
    # Best possible horizontal/vertical structural lower bound, even
    # ignoring the nonzero hover-probe braking time and all measured drift.
    h = pictures[0][0]["profile"]["body"]
    margin = 0.08 + 0.03 + (0.03 + pictures[0][0]["profile"]["wind"]) * 0.35
    r = math.hypot(h[0], h[2]) + margin
    tests.append({"name": "ideal-today-0", "half": [r, h[1] + margin, r], "move": 0.5})
    file = root / "widths.json"
    file.write_text(json.dumps(tests, allow_nan=False))
    raw = subprocess.check_output(
        [".swift-scratch/Sortie/release/Sortie", "metre-fit", "home", file], text=True
    )
    (root / "widths.txt").write_text(raw)
    by_name = {}
    for line in raw.splitlines():
        name, mode, width = line.split()
        by_name.setdefault(name, {})[mode] = int(width)
    lines = [
        "| Envelope · cm | Rank | Half X, Z | Half Y | Door | Room | Room 90% |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    labels = {
        "today": "Current",
        "tracker": "Capture floor",
        "once": "+ one age",
        "bench": "+ speed floor",
    }
    for test in tests:
        name, stage, q = test["name"].split("-")
        row = by_name[test["name"]]
        x, y, _ = test["half"]
        values = " | ".join(
            str(row[k]) if row[k] > 0 else "—" for k in ["door", "room", "room90"]
        )
        if name == "passage":
            values = values.split(" | ")[0] + " | — | —"
        lines.append(
            f"| {name.title()} · {labels[stage]} | P{q} | {100 * x:.1f} | {100 * y:.1f} | {values} |"
        )
    lines.extend(
        [
            "",
            f"Passage uses the {len(fixed)} locked fixes among {len(frames)} doorway exposures within 50 cm of the jamb (frames {frames[0]}–{frames[-1]}). At each fix, use a 10 cm forward stopping query, measured rates, real position estimate and offset from the 112 cm high opening centre. Test the largest horizontal and vertical extent at the jamb. A dash in Door means even infinite width cannot restore headroom. No passage width is asserted for missing locks. This sensitivity holds imagery fixed as the opening changes.",
        ]
    )
    return lines


def scope(group):
    return [s[0] for t, s in group if s]


def geometry(root):
    lines = [
        "| Geometry only · no tracker | Grid cm | Fixed m² | Max horizontal / vertical half cm | Two angles | Next cm | At 39 / 40 cm | With passage XZ / Y half cm | Two angles |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for site in ("home", "door-80", "factory"):
        for step in ("0.4", "0.2", "0.1"):
            path = root / f"{site}-{step}.txt"
            spacing, area, _, cm, score, plus, failure, a, b, passage, passed = map(
                float, path.read_text().split()
            )
            if not score >= 0.9 > failure or cm + 1 != plus:
                raise ValueError("Unbracketed geometry")
            if passed < 0.90 or not (0 < passage <= cm):
                raise ValueError("No valid passage")
            crossing = (
                f"{passage:.0f} / {passage - math.hypot(14, 14) + 6:.1f}"
                if site != "factory"
                else "—"
            )
            seen = f"{passed:.2%}" if site != "factory" else "—"
            lines.append(
                f"| {site} | {spacing * 100:.0f} | {area:.1f} | {cm:.0f} / {cm - math.hypot(14, 14) + 6:.1f} | {score:.2%} | {failure:.2%} | {a:.2%} / {b:.2%} | {crossing} | {seen} |"
            )
    return lines


def rooms(root):
    lines = [
        "| Simulated · real tracker | Seconds | Locks / pictures | Launch | Flying pictures | Horizontal range from pad cm | Contact |",
        "|---|---:|---:|---:|---:|---:|---|",
    ]
    fixtures = (
        sorted(root.glob("room-*"))
        + sorted((root / "long").glob("room-*"))
        + [root / "door-80", root / "home"]
    )
    if len(fixtures) < 14:
        raise ValueError("Missing fixture recordings")
    launches = []
    moved = []
    mins = []
    wall = rows(root / "doorway-path/trace.jsonl")[-1]["capture"][2] + 2.4
    for d in fixtures:
        outcome = json.loads((d / "outcome.json").read_text())
        data = rows(d / "trace.jsonl")
        locks = sum(r.get("fix", {}).get("lock", False) for r in data)
        flying = sum(r["flight"] == "flying" for r in data)
        distance = max(math.hypot(*r["body"]["position"][::2]) for r in data)
        if d.name.startswith("room-"):
            width = int(d.name.split("-")[1])
            if "launch" in outcome:
                launches.append(width)
            if distance >= 0.5:
                moved.append(width)
        else:
            mins.append(
                f"{d.name} {100 * (min(r['body']['position'][2] for r in data) - wall):.1f} cm"
            )
        lines.append(
            f"| {d.name} | {len(data) / 10:.1f} | {locks} / {len(data)} | {'yes' if 'launch' in outcome else 'no'} | {flying} | {distance * 100:.1f} | {outcome['contact']} |"
        )
    launched = f"{min(launches)} cm" if launches else "none"
    travel = f"{min(moved)} cm" if moved else "none"
    lines.extend(
        [
            "",
            f"Smallest tested square with a launch — {launched}. Smallest reaching 50 cm horizontal range — {travel}. Closest approach of the true centre to the near face (positive is still short) — {', '.join(mins)}. The original home has a 146 cm opening. The 9 s and 60 s windows use the same seed, so the shorter prefix is not an independent trial.",
        ]
    )
    return lines


def report(root):
    home = root / "home"
    ticks, pictures, count = measurements(home)
    ranch, other, _ = measurements(root / "ranch")
    flying = [(t, s) for t, s in pictures if t["telemetry"]["flight"] == "flying"]
    ascent = [(t, s) for t, s in pictures if t["telemetry"]["flight"] == "takingOff"]
    launch = [parts(t, t["sweeps"][0]) for t in ticks if t["takeOff"] and t["sweeps"]]
    flight = scope(flying)
    batches = [flight, launch, scope(ascent)]
    chart(root.parent / "metre.png", batches)

    def fresh(pair):
        t, _ = pair
        return "bound" in t and abs(t["capture"]["time"] - (0.25 + t["n"] * 0.1)) < 1e-6

    actual = [truth(t) for t, s in flying if fresh((t, s))]
    metric = {
        "Home": actual,
        "Door path": prescribed(root / "doorway-path"),
        "Barn path": prescribed(root / "ranch-path"),
    }
    field = [
        truth(t)
        for t, s in other
        if fresh((t, s)) and t["telemetry"]["flight"] == "flying"
    ]
    if field:
        metric["Ranch flight"] = field
    metric["Ascent"] = [truth(t) for t, s in ascent if fresh((t, s))]
    starts = [t["probes"] for t, s in flying if t["probes"]]
    by_cap = sum(
        all(p["asked"] > p["cap"] * pict["confidence"] for p in pict["probes"])
        for pict, _ in flying
        if pict["probes"]
    )
    full = sum(
        any(p["actual"] >= p["asked"] * (1 - 256 * math.ulp(1.0)) for p in probes)
        for probes in starts
    )
    raw_cap = sum(all(p["asked"] > p["cap"] for p in probes) for probes in starts)
    total, terms = anchored(home, ticks)
    stopped, censored = stops(ticks)
    raw = [prescribed(root / d, True) for d in ("doorway-path", "ranch-path")]
    scenario = " · ".join(
        f"{label} {sum(t['error'] > t['bound'] for t in series)} / {len(series)}"
        for label, series in zip(["door", "barn"], raw, strict=True)
    )
    ranch_result = json.loads((root / "ranch/outcome.json").read_text())
    launch_decision = next(t for t in ticks if t["action"] == "takeOff")
    rise = parts(launch_decision, launch_decision["sweeps"][0])
    y0 = launch_decision["truth"]["position"][1]
    gain = max(
        t["truth"]["position"][1] - y0
        for t in ticks
        if t["telemetry"]["flight"] == "takingOff"
    )

    def ratio(rows):
        return pair((r["error"] / r["bound"] for r in rows), 1)

    def cost(label, samples):
        return pair(
            sum(t[0] for k, t in s["terms"].items() if label in k) for s in samples
        )

    totals = (
        {
            key: percentile((r[key] for r in terms), 0.5)
            for key in (
                "floor",
                "range",
                "reprojection",
                "quality",
                "disagreement",
                "lever",
                "common",
                "timing",
            )
        }
        if terms
        else {}
    )
    near = [r for r in terms if 0.10 <= r["bound"] <= 0.12]
    largest = max(totals, key=totals.get) if totals else None
    finding = (
        f"The largest median contribution in verified anchored fits was {largest} at {100 * totals[largest]:.2f} cm."
        if largest
        else "No anchored attribution could be verified."
    )
    home_result = json.loads((home / "outcome.json").read_text())
    lines = [
        "# Simulated · The one metre",
        "",
        "Seed 2, real DroneTracker, DroneExplorer and FlightGuardCore. Measurements only. No guard or tracker changes. The optical timing, disturbances and dimensions below belong to the simulated aircraft. Earlier ScanSim coverage measured with a stand-in tracker is outside this audit.",
        "",
        f"The first flying query had horizontal half-width {pair(s['half'][0] for s in flight)} cm and vertical half-height {pair(s['half'][1] for s in flight)} cm (median / P95). Wind alone used {cost('wind', flight)} cm and velocity uncertainty {cost('velocity', flight)} cm, across age, reaction and braking. Capture used {cost('Capture', flight)} cm. The second radial age term, already included in wind and velocity, used {cost('Reaction age', flight)} cm. Even zero motion at both existing uncertainty floors cannot fit an 80 cm opening.",
        "",
        f"Home recorded {len(pictures)} pictures over {len(pictures) / 10:g} s. {len(actual)} fresh flying locks matched truth. Real tracker two-angle surface coverage was {home_result['surface']:.2%}. Home truncated {home_result['truncated']}, landed {home_result['landed']}, contact {home_result['contact']}. The ranch run lasted {ranch_result['time']:.1f} s, landed {ranch_result['landed']}, contact {ranch_result['contact']}.",
        "",
        "![Simulated · recorded box components](metre.png)",
        "",
        "## Checked half-extents",
        "",
        f"Every recorded home freeTravel query on the live wish was reconstructed per axis to 1e−8 m, including binary search and measured braking paths. There were {count:,} queries across {len(ticks)} home ticks. [All terms](metre/home/boxes.jsonl) · [Guard inputs, measured truth and probes](metre/home/metre.jsonl) · [Pictures and decisions](metre/home/trace.jsonl). Join by n. A missing n marks a watchdog tick between pictures. The JSON lines include empty sweep lists when the guard never queried travel.",
        "",
        f"One observation per exposure at guard evaluation, first spatial query only. Flying {len(flight)} / {len(flying)}. Automatic ascent {len(batches[2])} / {len(ascent)}. Launch is the requested vertical rise across {len(launch)} take-off ticks including retries. A held estimate may serve an undelivered exposure. The truth comparison below uses only fresh matched fixes. First queries can be rejected and shortened. They need not equal the last proved box.",
        "",
        "Centimetres, median / nearest-rank P95. X and Z are equal because the yaw radius, cross-drift margin and heading spread apply to both. Totals are quantiles of the complete box. Adding separate quantiles need not reproduce them.",
        "",
        *component_table(batches),
        "",
        f"Successful launch at {launch_decision['now']:.2f} s tested a {100 * rise['half'][0]:.2f} × {100 * rise['half'][1]:.2f} × {100 * rise['half'][2]:.2f} cm half-box over {100 * rise['length']:.0f} cm straight up. True rise through the automatic ascent ticks was {100 * gain:.2f} cm. The 132 cm profile excursion comes from Simulated/World.swift 67–73 and needs the sticks and land tests. The measured stop paths are checked separately.",
        "",
        "## Distance along the path",
        "",
        f"Stop length is v × (0.35 + age) plus v² / (2 × 1.2). For first flying queries the reaction length was {pair(s['axial'][0] for s in flight)} cm and braking length {pair(s['axial'][1] for s in flight)} cm. These are travel along the ray, separate from the radial box. Hover uses a 1 mm test. A launch uses the profile excursion. The reaction and braking rows above are only the extra radial drift during those periods.",
        "",
        f"The 50 cm request was a speed obtained by inverting this equation. On {len(starts)} refused pictures another ray started moving. On {raw_cap} all moving alternatives already had a lower local speed cap than requested. Including confidence, that count was {by_cap}. Full speed on at least one ray occurred on {full} pictures. Probe speeds requested {pair(p['asked'] for group in starts for p in group)} cm/s and delivered {pair(p['actual'] for group in starts for p in group)} cm/s. Guard shortening, clearance and axis saturation can apply too. A reduced speed does not preclude covering 50 cm across many ticks.",
        "",
        f"After a moving command became neutral above 3 cm/s, {len(stopped)} spells reached ≤3 cm/s before the next translation and {censored} were censored. Peak displacement {pair(x[0] for x in stopped)} cm versus {pair(x[1] for x in stopped)} cm from the stop formula using initial truth speed. Elapsed {pair((x[2] for x in stopped), 1000)} ms. A neutral command is different from a missed watchdog. These observations cannot certify the worst case.",
        "",
        "## Observed versus allowed",
        "",
        f"Door and barn are prescribed 15 s camera paths with the same real tracker, optics, codec and jitter. They issue no commands. The door is closed during spin and open during passage. The barn path moves 4 m parallel to the east barn, 2.5 m off the facade. The ranch closed-loop run had {len(ranch)} ticks, launch {'accepted' if 'launch' in ranch_result else 'refused'} and {len(field)} fresh flying locks. Raw path over-bound counts without link or codec — {scenario}.",
        "",
        *truth_table(metric),
        "",
        f"Home error divided by bound {ratio(actual)}. The 3 cm structural camera floor alone would have missed {sum(r['error'] > 0.03 for r in actual)} home fixes, {sum(r['error'] > 0.03 for r in metric['Door path'])} door fixes and {sum(r['error'] > 0.03 for r in metric['Barn path'])} barn fixes. Unlocked pictures have no valid claimed position and are excluded. The home profile reserves 45 cm/s even indoors. Wind forcing measures only the wind vector times 0.012 sin(0.7t). Independent oscillation, residual noise, wall interaction and fault gusts are separate. The prescribed paths have no physical gust injection. The simulated body is always upright with arbitrary yaw. Tilt estimates are entirely registration error. Transverse motion is relative to the requested axis (vertical for hover or turn) or the prescribed horizontal path. Predictions use a constant velocity over the true delay. Neither is a stopping test.",
        "",
        "Stamp lag is the full exposure-to-arrival offset. Tracker.swift 324–359 models a uniform ±80 ms residual. Some arrivals exceed 80 ms. The altitude and timing columns compare actual values in the simulation. They cannot certify a bound on exposure-time residuals under reordering or an unknown clock offset.",
        "",
        "Tracker.swift 329–348 starts with 5 cm/s sigma. With fresh controller telemetry, default motion noise is 8 cm/s sigma before residual disagreement. The latter alone yields 24 cm/s at three sigma. Compare this with the measured velocity errors above. The 3 cm/s sensitivity later is the guard’s structural floor, below either tracker setting. The 45 cm/s disturbance reserve covers much more than the nominal wind in this seed. No forced gust, link failure or emergency braking was exercised.",
        "",
        "## Inside C’s position estimate",
        "",
        f"Read-only native return observation, matched to Swift by stamp. {len(terms)} / {total} well-supported fixed spin fits closed both the C++ and final Swift equations within 1e−8 m. Require at least 50 support and eight cells, no reused local floor and zero accumulated drift. Report only this verified subset. The quality inversion uses actual confidence, gradients and retention. [Per-frame contributions](metre/home/anchored.jsonl).",
        "",
        "| Three-sigma contribution | cm · median / P95 |",
        "|---|---:|",
        *(
            f"| {label} | {pair(r[key] for r in terms)} |"
            for key, label in [
                ("floor", "Fixed fit allowance"),
                ("range", "Spin depth × distance / √effective cells"),
                ("reprojection", "RMS projected at range"),
                ("quality", "Detail and retention penalty"),
                ("disagreement", "Motion disagreement in quadrature"),
                ("lever", "Long-range lever"),
                ("common", "Common triangulation term"),
                ("timing", "Exposure delay in quadrature"),
                ("bound", "Final allowance"),
                ("error", "True exposure error"),
            ]
        ),
        "",
        finding,
        "",
        f"Among those fits, {len(near)} were in the 10–12 cm band. Their median / P95 true error was {pair(r['error'] for r in near)} cm. Range contributed {pair(r['range'] for r in near)} cm, lever {pair(r['lever'] for r in near)} cm and timing {pair(r['timing'] for r in near)} cm. Simulated/Spin.swift 75 reports relative depth error 0.008. That fraction of mean range is divided by the square root of effective cells, then tripled. A single 11 cm example does not describe this whole flight.",
        "",
        "Tracking.cpp 506–554 caps independent observations at half the occupied 4 × 3 cells. The fixed 8 mm sigma contributes 2.4 cm at three sigma before depth, reprojection, disagreement and quality costs. The Swift floor is only 3 cm, not 11 cm. Mapped fits use a different branch with a 2 cm sigma base and inherited uncertainty. Stable in-room fits cannot establish that those costs can be dropped for a new room.",
        "",
        "## Geometric target",
        "",
        *geometry(root),
        "",
        "Geometry only, no tracker or time limit. Home 1, the same home with the 146 cm opening narrowed to 80 cm, and the seed 2 factory aisle x −1…9, z −13…−1 m with pad (2, −5). The aisle result applies to that bay. Targets are 20 cm or finer surface patches, area weighted. Only launch-connected free centres count. Six-axis lattice edges are continuous SimBox.intersects sweeps. Require two unobstructed rays 0.35–5 m long, incidence cosine above 0.15, separation at least 15°. The denominator is fixed for each grid at the body yaw radius plus 8 cm. No map, flight time, texture, camera pitch or planning constraint. The reported maximum is on this grid at 1 cm resolution, not a continuous-space theorem.",
        "",
        "The shape family adds one common margin to a 19.80 cm horizontal yaw radius and 6 cm vertical half-height. All three axes matter. The next-cm column gives the failing score one centimetre above the last pass. Strict grazing means a 40 cm half-width cannot pass 80 cm. The final columns require both the 90% score and a reachable centre at least one metre beyond the partition. This excludes views through a door that the box cannot enter. The factory bay has no such partition.",
        "",
        "## Width checks",
        "",
        *widths(root, pictures),
        "",
        "Each cell is an integer-centimetre simulator test. Door is a centred passage through 12 cm thick jambs under a 224 cm lintel. Room requires a centred 50 cm move in a square under a 270 cm ceiling. Room 90% additionally needs two views of at least 90% of all six bare faces, tested on a 5³ witness grid. Dash means the height fails or the room did not reach the score by 5 m. All collisions include contact. The solver verifies the passing width and the adjacent narrower failure.",
        "",
        "Checked uses actual first-query half-extents. Straight normalizes to a horizontal 10 cm stopping sweep with the same measured motion and delay. Each rank pairs marginal horizontal and vertical quantiles. P100 envelopes all sampled boxes. Ideal P0 is a structural lower bound with zero age, zero speed, zero tilt, no spread, no residual discrepancy, and both uncertainty floors. It is not an observed guard query. The tracker-only sensitivity replaces the capture allowance with the structural 3 cm floor. Once additionally removes one repeated velocity and wind age. Speed floor also replaces velocity uncertainty by the 3 cm/s three-sigma minimum. These are offline proof targets. No modified estimate, wind, body, braking rate or delay was sent to the guard. The room path length is the space required to manoeuvre, independent of the requested stopping distance.",
        "",
        *rooms(root),
        "",
        "These are real closed-loop simulated trials with the unmodified guard. Physical fixtures change the rendered walls and spin. A launch, brief translation or successful swept-box test cannot establish a completed scan or the five consecutive room passes required by BENCH. The smallest operational room and doorway remain unproven without sustained closed-loop passage and coverage.",
    ]
    lines.extend(["", (Path(__file__).parent / "metre/CONTRACT.md").read_text()])
    (root.parent / "metre.md").write_text(position_notice.markdown("\n".join(lines)) + "\n")


if __name__ == "__main__":
    report(Path(sys.argv[1]))
