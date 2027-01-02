"""Audit only after flight. Consume every exposure, including losses and outliers."""

import json
import math
from itertools import groupby
from statistics import fmean, median

import position_notice
import exits
import losses
import precision
import wall_mode

HEADER = "Locks | Past | Worst | Error m | Along m | Side m | Up m | Heading ° | Scale % | Pairs | Moving <30 cm | Median bound m"


def diff(a, b):
    return [x - y for x, y in zip(a, b, strict=True)]


def yaw(q):
    x, y, z, w = q
    if not math.isclose(math.hypot(*q), 1, abs_tol=0.001):
        raise ValueError("Invalid rotation")
    return math.atan2(-2 * (x * z + y * w), 1 - 2 * (x * x + y * y))


def error_rows(data, straight=False):
    distance = 0.0
    poses = []
    for n, t in enumerate(data):
        if (
            t["n"] != n
            or abs(t["time"] - 0.25 - n * 0.1) > 1e-6
            or not math.isfinite(t["time"])
        ):
            raise ValueError(f"Wrong exposure {n}")
        p = t["body"]["position"]
        if not math.isfinite(math.hypot(*p)) or len(p) != 3:
            raise ValueError("Invalid truth")
        if n:
            distance += math.dist(p, poses[-1][0])
        estimate = t.get("estimate")
        q = estimate["position"] if estimate else None
        poses.append((p, q))
        row = {
            "n": n,
            "time": t["time"],
            "distance": distance,
            "leg": t["leg"],
            "lock": q is not None,
            "cruise": (120 <= n < 1580) if straight else (80 <= n < 6960),
            "clearance": t.get("clearance", 0),
            "camera": t.get("source") == "camera" and t.get("cameraLock", False),
        }
        if q is None:
            if "bound" in t:
                raise ValueError("Bound without position")
        else:
            b = t["bound"]
            delta = diff(q, p)
            err = math.hypot(*delta)
            if not t["delivered"] or not (math.isfinite(err) and 0 < b < math.inf):
                raise ValueError("Invalid fix")
            angle = yaw(estimate["rotation"]) - yaw(t["body"]["rotation"])
            row.update(
                error=err,
                bound=b,
                ratio=err / b,
                height=delta[1],
                heading=math.degrees(math.atan2(math.sin(angle), math.cos(angle))),
            )
            # Centred tangent across 0.2 s. Suppress horizontal components at rest.
            v = diff(
                data[min(n + 1, len(data) - 1)]["body"]["position"],
                poses[max(0, n - 1)][0],
            )
            speed = math.hypot(v[0], v[2])
            if speed > (0.01 if n in (0, len(data) - 1) else 0.02):
                row["along"] = (delta[0] * v[0] + delta[2] * v[2]) / speed
                row["side"] = (delta[2] * v[0] - delta[0] * v[2]) / speed
            if n >= 50 and t["leg"] == data[n - 50]["leg"]:
                a, c = poses[n - 50]
                base = math.dist(p, a)
                if c is not None and base >= 2:
                    row["scale"] = 100 * (math.dist(q, c) / base - 1)
        row["moving"] = "along" in row
        yield row


def stats(rows):
    fixes = [r for r in rows if r["lock"]]
    bad = [r for r in fixes if r["error"] > r["bound"]]

    def rms(k):
        vals = [r[k] for r in rows if k in r]
        return f"{math.sqrt(fmean(x * x for x in vals)):.3f}" if vals else "—"

    worst = max(fixes, key=lambda r: r["ratio"], default=None)
    return [
        f"{len(fixes)}/{len(rows)}",
        len(bad),
        f"{worst['ratio']:.3f} × at {worst['n']}" if worst else "—",
        *(rms(k) for k in ["error", "along", "side", "height", "heading", "scale"]),
        sum("scale" in r for r in rows),
        sum("along" in r and r["bound"] < 0.30 for r in fixes),
        f"{median(r['bound'] for r in fixes):.3f}" if fixes else "—",
    ]


def paired_inputs(folder, data):
    # Compare every input, including rendered sensor statistics and loss mask.
    name = folder.name.replace("-gps-", "-camera-")
    with (folder.parent / name / "ticks.jsonl").open() as partner:
        for n, (t, raw) in enumerate(zip(data, partner, strict=True)):
            reference = json.loads(raw)
            fields = (
                "body",
                "camera",
                "telemetry",
                "sensor",
                "time",
                "link",
                "delivered",
                "n",
            )
            if any(t[k] != reference[k] for k in fields) or "satellite" in reference:
                raise ValueError(f"Unpaired input at {n}")
            if ("satellite" in t) != (n % 2 == 0):
                raise ValueError(f"Receiver cadence at {n}")
            if n % 2:
                continue
            packet = t["satellite"]
            if (
                packet["time"] < t["telemetry"]["receivedAt"]
                or packet["time"] != t["time"]
            ):
                raise ValueError("Wrong satellite timestamp")
            if not (
                0 < packet["horizontalError"] < math.inf
                and 0 < packet["verticalError"] < math.inf
                and 0 <= packet["obstruction"] <= 1
            ):
                raise ValueError("Invalid satellite accuracy")
            fields = ("longitude", "latitude", "altitude")
            if "gpsResidual" in t:
                if not (
                    abs(packet["longitude"]) <= 180
                    and abs(packet["latitude"]) <= 90
                    and abs(packet["altitude"]) < 100000
                    and math.isfinite(math.hypot(*t["gpsResidual"]))
                ):
                    raise ValueError("Invalid receiver fix")
            elif any(k in packet for k in fields):
                raise ValueError("Missing receiver error")


def score(folder, pairing=None):
    outcome = json.loads((folder / "outcome.json").read_text())
    data = [
        json.loads(line) for line in (folder / "ticks.jsonl").read_text().splitlines()
    ]
    cue = outcome.get("cue", "none")
    prefix = "survey" if cue == "none" else f"survey-{cue}"
    if cue == "gps":
        paired_inputs(folder, data)
    if (
        outcome["tracker"] != "DroneTracker"
        or not data
        or (
            folder.name.startswith("survey-")
            and folder.name != f"{prefix}-{outcome['seed']}"
        )
        or len(data) != outcome["seconds"] * 10
        or not 0 < math.hypot(*outcome["wind"]) < math.inf
    ):
        raise ValueError("Missing survey, wind or tracker")
    straight = outcome["shape"] == "straight"
    if straight != folder.name.startswith("straight-"):
        raise ValueError("Wrong survey shape")
    rows = list(error_rows(data, straight))
    measures = precision.precision(rows)
    revisits, supported = precision.recovery(data, rows)
    with (folder / "errors.jsonl").open("w") as file:
        for r in rows:
            print(json.dumps(dict(r, positionWarning=position_notice.WARNING), allow_nan=False), file=file)
    total = stats(rows)
    moved = sum("along" in r for r in rows)
    travel = sum(
        rows[i]["distance"] - rows[i - 1]["distance"]
        for i in range(1, len(rows))
        if "along" in rows[i]
    )
    d = rows[-1]["distance"]
    past = total[1]
    complete = (
        outcome["seconds"] == (170 if straight else 720)
        and not outcome["replay"]
        and 0 <= outcome["landingError"] < 1e-6
        and math.dist(data[-1]["body"]["position"], data[0]["body"]["position"]) < 1e-6
    )
    status = (
        "FAIL"
        if past
        else "INCOMPLETE"
        if not complete or travel < 20 or d < 20
        else "FAIL"
        if measures["availability"] < 0.9 or measures["useful"] < 0.9 or not supported
        else "PASS"
    )
    detail = [
        "# Simulated · real DroneTracker · " + folder.name,
        "",
        "[Every exposure](errors.jsonl) · [Camera and estimate](ticks.jsonl)",
        "",
    ]
    for field, step, unit in [("n", 300, "s"), ("distance", 50, "m")]:
        detail.extend(
            [f"| From {unit} | Time s | Path m | {HEADER} |", "|---:|" + "---:|" * 14]
        )
        for k, g in groupby(
            rows, lambda r, field=field, step=step: int(r[field] // step)
        ):
            chunk = list(g)
            detail.append(
                line(
                    [
                        k * step / (10 if field == "n" else 1),
                        f"{chunk[0]['n'] / 10:.1f}–{chunk[-1]['n'] / 10:.1f}",
                        f"{chunk[0]['distance']:.1f}–{chunk[-1]['distance']:.1f}",
                        *stats(chunk),
                    ]
                )
            )
        detail.append("")
    (folder / "survey.md").write_text(
        wall_mode.label("\n".join(detail), wall_mode.read(folder))
    )
    values = [
        f"[{folder.name}]({folder.name}/survey.md)",
        outcome["shape"],
        outcome["seconds"],
        f"{d:.1f}",
        moved,
        *total,
        outcome.get("readings", "perfect-readings"),
        *measures["values"],
        revisits,
        status,
    ]
    if pairing is not None and cue in ("gps", "camera"):
        fixes = [t["gpsResidual"] for t in data if "gpsResidual" in t]
        rms = math.sqrt(fmean(x * x + z * z for x, _, z in fixes)) if fixes else None
        pairing.setdefault(outcome["seed"], {})[cue] = (
            f"{total[0]} · {total[1]} · {total[-2]}/{moved} · {total[-1]}",
            f"{len(fixes)}/{sum('satellite' in t for t in data)}",
            f"{rms:.2f}" if rms is not None else "—",
            sum(t.get("source") == "gps" for t in data),
        )
    return values, status


def line(values):
    return "| " + " | ".join(map(str, values)) + " |"


def report(out, keys):
    rows = []
    failed = []
    diagnostics = {}
    pairs = {}
    for key in keys:
        folder = out / key.replace(":", "-")
        try:
            exits.check(folder)
            values, status = score(folder, pairs)
            diagnostics[folder.name] = losses.analyze(folder)
            rows.append(line(values))
            if status != "PASS":
                failed.append(folder.name)
        except (OSError, ValueError, KeyError, TypeError) as err:
            rows.append(line([folder.name, "invalid", *(["—"] * 24), "FAIL"]))
            print(folder, err)
            failed.append(folder.name)
    refs = json.loads((out / "refs.json").read_text())
    parts = [
        "# Simulated · real DroneTracker · fixed ranch surveys",
        "",
        " ".join(f"{k} {v}" for k, v in refs.items()),
        "",
        "| Survey | Route | Seconds | Path m | Moving locks | "
        + HEADER
        + " | Readings | "
        + precision.HEADER
        + " | Ground ↓ / supported / repeat | Result |",
        "|---|---|" + "---:|" * 25,
        *rows,
        "",
        *losses.tables(diagnostics),
        precision.NOTE,
        "",
        "Cruise excludes the scripted launch and descent. Ground counts drops from the previous locked bound / tight camera locks with a tracker anchor or loop closure / centre pixels returning to a delivered 1 m ground cell after ≥20 s and ≥20 m. At least one supported revisit is required, with a drop after the last oversized cruise bound, if any. This is evidence of coincident recovery, not proof of which landmarks C used.",
        "",
        "Any usable position outside its stated exposure bound fails the flight. A short window, under 20 m of travel ending in moving locks, or missing return cannot pass. This tests localization only. Click a seed for 30 s and 50 m intervals. Component errors are RMS. Worst gives the maximum ratio and its zero-based picture. The median bound covers all locks. Moving <30 cm counts moving locks strictly inside the camera precision threshold by stated radius alone. It cannot prove camera availability, mapping or clearance. Locks include every usable pose, including hover and outliers. Along and rightward errors use the horizontal path tangent above 0.10 m/s. Scale is signed chord length error relative to truth over five seconds on the same leg, with two locked endpoints at least 2 m apart. Gaps remain missing. Errors per picture are signed in errors.jsonl.",
        "",
        "FAIL " + ", ".join(failed) if failed else "PASS",
        "",
    ]
    if pairs:
        panel = [
            "## Paired cues · simulated GPS assumptions",
            "",
            "Locks · past bound · moving <30 cm / moving locks · median bound (m). GPS positions count estimates with GPS as the reported source. A received fix can be rejected by C.",
            "",
            "| Seed | Camera | Camera + GPS | Fixes / scheduled | GPS horizontal RMS m | GPS positions |",
            "|---:|---|---|---:|---:|---:|",
        ]
        for seed, arms in pairs.items():
            gps = arms.get("gps", ["invalid", "—", "—", "—"])
            panel.append(line([seed, arms.get("camera", ["invalid"])[0], *gps]))
        panel.extend(
            [
                "",
                "All GPS settings assumed. 5 Hz. Horizontal per-axis σ 1.2–5 m and vertical σ 1.6 times as large. Bias and jitter correlation times 45 and 1.5 s. Outages average 1.2–5 s. Nearby buildings and canopy increase both noise and outage risk. See the harness README.",
                "",
            ]
        )
        parts[4:4] = panel
    text = wall_mode.label("\n".join(parts), wall_mode.read(out))
    (out / "summary.md").write_text(text)
    print(text)
    return bool(failed)
