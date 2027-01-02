"""Offline measurement only. Never supplies pose, map evidence or a flight command."""

import csv
import json
import math
from statistics import median

import position_notice
from evidence import rows


def norm(v):
    return math.hypot(*v)


def diff(a, b):
    return [x - y for x, y in zip(a, b, strict=True)]


def cross(v, u):
    x, y, z = v
    a, b, c = u
    return [y * c - z * b, z * a - x * c, x * b - y * a]


def rotate(q, v):
    z = cross(q[:3], v)
    w = cross(q[:3], [i + q[3] * j for i, j in zip(z, v, strict=True)])
    return [i + 2 * j / norm(q) ** 2 for i, j in zip(v, w, strict=True)]


def heading(q):
    x, _, z = rotate(q, [0, 0, -1])
    return math.atan2(x, -z)


def percentile(values, p=0.95):
    v = sorted(values)
    if not v or not all(map(math.isfinite, v)):
        raise ValueError("Missing or non-finite sample")
    return v[math.ceil(len(v) * p) - 1] if p != 0.5 else median(v)


def stop(v, reaction, brake):
    return v * reaction + v * v / (2 * brake)


def invert(distance, reaction, brake):
    a = reaction * brake
    return math.sqrt(a * a + 2 * distance * brake) - a


def parts(t, sweep):
    """Expand FlightGuard.step and PoseEstimate.sweepBound, retaining addition order.
    Pair entries are X=Z and Y half sizes, in metres. Axial travel is separate."""
    prof = t["profile"]
    extent = prof["body"]
    r = math.hypot(extent[0], extent[2])
    q = t["body"]["rotation"]
    up = rotate(q, [0, 1, 0])
    tilt = math.hypot(up[0], up[2])
    fc = t["telemetry"]
    age = t["now"] - min(t["stamp"], fc["receivedAt"])
    wind, brake = prof["wind"], prof["brake"]
    v = t["velocityError"]
    direction = sweep["unit"]
    length = sweep["limit"]
    if not (
        0 <= age <= 0.5
        and 0 <= v < math.inf
        and 0 <= wind < math.inf
        and 0 < brake < math.inf
        and 0 < length < math.inf
        and math.isclose(norm(direction), 1, abs_tol=1e-10)
    ):
        raise ValueError("Invalid age, drift or sweep")
    rate = 3 * max(0.01, v)
    reaction = 0.35 + age
    measured = [rotate(q, fc["velocity"]), t.get("rate", [0, 0, 0])]
    momentum = max(map(norm, measured))
    request = t["wish"]
    turning = t["phase"] != "hover" and abs(t["turn"]) > 0.1
    axis = [0, 1, 0]
    if not turning and t["phase"] in ("explore", "goHome") and norm(request) > 0:
        axis = [x / norm(request) for x in request]
    lateral = max(norm(cross(v, axis)) for v in measured)
    discrepancy = abs(
        t["body"]["position"][1] - t.get("height", t["body"]["position"][1])
    )
    candidate = 0 if t["takeOff"] else invert(length, reaction, brake)
    speed = max(momentum, candidate)
    spread = (
        length
        * math.hypot(direction[0], direction[2])
        * math.sin(0.15 + 0.1 * reaction)
    )

    def iso(value):
        return [value, value]

    terms = {
        "Yaw body": [r, extent[1]],
        "Tilt": [extent[1] * tilt, r * tilt],
        "Buffer": iso(0.08),
        "Capture": iso(t["bound"]),
        "Age · velocity": iso(rate * age),
        "Age · wind": iso(wind * age),
        "Reaction · velocity": iso(0.35 * rate),
        "Reaction · wind": iso(0.35 * wind),
        "Reaction age · velocity": iso(rate * age),
        "Reaction age · wind": iso(wind * age),
        "Cross · reaction": iso(lateral * reaction),
        "Cross · braking": iso(lateral * lateral / (2 * brake)),
        "Height": [0, discrepancy],
        "Heading": [spread, 0],
        "Braking · velocity": iso(rate * speed / brake),
        "Braking · wind": iso(wind * speed / brake),
    }
    x, y = (sum(a[i] for a in terms.values()) for i in [0, 1])
    if not all(math.isfinite(a) and a >= 0 for pair in terms.values() for a in pair):
        raise ValueError("Invalid envelope")
    if "half" in sweep and norm(diff(sweep["half"], [x, y, x])) > 1e-8:
        raise ValueError(
            f"Unexplained sweep at {t.get('n')}: {sweep['half']} vs {x, y, x}"
        )
    return {
        "terms": terms,
        "half": [x, y, x],
        "age": age,
        "momentum": momentum,
        "velocity": rate,
        "reaction": reaction,
        "candidate": candidate,
        "speed": speed,
        "lateral": lateral,
        "axial": [reaction * candidate, candidate * candidate / (2 * brake)],
        "unit": direction,
        "length": length,
        "proved": sweep.get("proved"),
    }


def measurements(root):
    ticks = rows(root / "metre.jsonl")
    exposures = rows(root / "trace.jsonl")
    pictures = []
    count = 0
    with (root / "boxes.jsonl").open("w") as f:
        for i, t in enumerate(ticks):
            if i and abs(t["now"] - ticks[i - 1]["now"] - 0.05) > 1e-7:
                raise ValueError("Tick order")
            sweeps = [parts(t, s) for s in t["sweeps"]]
            count += len(sweeps)
            entry = {
                "now": t["now"],
                "n": t.get("n"),
                "flight": t["telemetry"]["flight"],
                "stamp": t["stamp"],
                "sweeps": sweeps,
                "takeOff": t["takeOff"],
                "reason": t["reason"],
                "action": t["action"],
            }
            print(json.dumps(dict(entry, positionWarning=position_notice.WARNING), allow_nan=False, separators=(",", ":")), file=f)
            if "n" in t:
                if t["n"] != len(pictures):
                    raise ValueError("Exposure order")
                row = exposures[t["n"]]
                if row["reason"] != t["reason"] or row["evaluated"] != t["now"]:
                    raise ValueError("Wrong replay")
                pictures.append((t, sweeps))
    if len(pictures) != len(exposures):
        raise ValueError("Missing exposure")
    return ticks, pictures, count


def truth(t):
    p = t["body"]["position"]
    at = t["capture"]
    now = t["truth"]
    q = t["body"]["rotation"]
    actual = diff(now["position"], at["position"])
    yaw = heading(q) - at["yaw"]
    fc = rotate(q, t["telemetry"]["velocity"])
    delay = now["time"] - at["time"]
    up = rotate(q, [0, 1, 0])
    result = {
        "tilt": math.atan2(math.hypot(up[0], up[2]), up[1]),
        "fcResidual": norm(diff(actual, [v * delay for v in fc])),
        "error": norm(diff(p, at["position"])),
        "lag": norm(actual),
        "delay": now["time"] - at["time"],
        "arrival": t["stamp"] - at["time"],
        "age": t["now"] - min(t["stamp"], t["telemetry"]["receivedAt"]),
        "heading": abs(math.atan2(math.sin(yaw), math.cos(yaw))),
        "height": abs(p[1] - at["position"][1]),
        "heightMotion": abs(actual[1]),
        "fcSpeed": norm(diff(fc, now["velocity"])),
        "speed": 3 * max(0.01, t["velocityError"]),
        "wind": norm(t["profile"]["breeze"]) * abs(0.012 * math.sin(t["now"] * 0.7)),
        "bound": t["bound"],
    }
    if "wish" in t:
        command = t["wish"]
        moving = (
            t["phase"] in ("explore", "goHome")
            and abs(t["turn"]) <= 0.1
            and norm(command) > 0
        )
        axis = [v / norm(command) for v in command] if moving else [0, 1, 0]
    else:
        axis = t["axis"]
    result["cross"] = norm(cross(actual, axis))
    result["transverse"] = norm(cross(now["velocity"], axis))
    if "height" in t:
        result["baro"] = abs(t["height"] - now["position"][1])
        result["heightAllowance"] = abs(t["height"] - p[1])
    if "rate" in t:
        result["velocity"] = norm(diff(t["rate"], at["velocity"]))
        result["residual"] = norm(diff(actual, [v * delay for v in t["rate"]]))
    return result


def prescribed(root, raw=False):
    data = rows(root / "trace.jsonl")
    out = []
    for r in data:
        p = r.get("raw" if raw else "fix")
        if not p or not p["lock"] or r["telemetry"]["flight"] != "flying":
            continue
        t = {
            "body": p["body"],
            "stamp": p["stamp"],
            "now": r["now"],
            "velocityError": p["velocityError"],
            "bound": p["bound"],
            "telemetry": r["telemetry"],
            "profile": {"breeze": [0, 0, 0]},
            "axis": [0, 0, -1] if root.name == "doorway-path" else [1, 0, 0],
            "height": data[0]["capture"][1] + r["telemetry"]["height"],
            "capture": {
                "position": r["capture"],
                "velocity": r["velocity"],
                "time": r["time"],
                "yaw": 0,
            },
            "truth": {
                "position": r["truth"],
                "velocity": r["current"],
                "time": r["now"],
            },
        }
        if "rate" in p:
            t["rate"] = p["rate"]
        out.append(truth(t))
    return out


def anchored(root, ticks):
    # Invert only the eligible anchored branch of Tracking.cpp. Require both
    # the native error and the final Swift bound to close independently.
    with (root / "terms.csv").open() as file:
        records = {
            float(line[0]): list(map(float, line[1:-1] if line[-1] == position_notice.WARNING else line[1:]))
            for line in csv.reader(file)
        }
    result = []
    total = 0
    for t in ticks:
        if "n" not in t or "bound" not in t or t["telemetry"]["flight"] != "flying":
            continue
        if t["stamp"] not in records:
            continue
        (
            native,
            confidence,
            support,
            cells,
            mapped,
            distance,
            spin,
            drift,
            disagreement,
            triangulated,
            floor,
            detail,
            retention,
            fx,
        ) = records[t["stamp"]]
        if mapped or drift or floor or cells < 8 or support < 50:
            continue
        total += 1
        quality = confidence / min(0.96, 0.05 / native)
        rms = math.sqrt(
            max(0, (detail * (0.55 + 0.45 * retention) / quality - 1) / 0.16)
        )
        depth = distance * spin / math.sqrt(cells / 2)
        fit = distance * rms / fx / math.sqrt(cells / 2)
        pixel = 0.025 * (1 - quality)
        local = 0.008 + depth + fit + pixel
        lever = max(0, distance - 2) * rms / fx
        disagreementCharge = math.hypot(local, disagreement) - local
        expected = math.hypot(local + disagreementCharge + lever, triangulated)
        if abs(expected - native) > 1e-8:
            continue
        delay = (
            math.hypot(norm(t["rate"]), t["velocityError"]) * 0.08 / math.sqrt(3)
            if "rate" in t
            else 0
        )
        final = math.hypot(native, delay)
        if abs(3 * max(0.01, final) - t["bound"]) > 1e-8:
            continue
        result.append(
            {
                "n": t["n"],
                "floor": 3 * 0.008,
                "range": 3 * depth,
                "reprojection": 3 * fit,
                "quality": 3 * pixel,
                "disagreement": 3 * disagreementCharge,
                "lever": 3 * lever,
                "common": 3 * max(0, native - local - disagreementCharge - lever),
                "timing": 3 * (final - native),
                "bound": t["bound"],
                "error": truth(t)["error"],
            }
        )
    with (root / "anchored.jsonl").open("w") as f:
        for row in result:
            print(json.dumps(dict(row, positionWarning=position_notice.WARNING), allow_nan=False), file=f)
    return total, result


def reductions(t, sample):
    bound = t["bound"]
    excess = bound - 0.03
    age = sum(
        sample["terms"][k][0]
        for k in ["Reaction age · wind", "Reaction age · velocity"]
    )
    velocity = (sample["velocity"] - 0.03) * (
        0.35 + sample["age"] + sample["speed"] / t["profile"]["brake"]
    )
    return [
        ("today", 0),
        ("tracker", excess),
        ("once", excess + age),
        ("bench", excess + age + velocity),
    ]


def passage_widths(root, profile):
    """Test the measured fix at the opening, without moving the jamb or updating the tracker."""
    path = rows(root / "trace.jsonl")
    # Passage.doorway ends 2.4 m beyond the near face.
    wall = path[-1]["capture"][2] + 2.4
    results = {}
    frames = []
    fixed = []
    for row in path:
        if abs(row["capture"][2] - wall) > 0.5:
            continue
        frames.append(row["n"])
        pose = row.get("fix")
        if not pose or not pose["lock"]:
            continue
        fixed.append(row["n"])
        t = dict(
            pose,
            now=row["now"],
            profile=profile,
            telemetry=row["telemetry"],
            height=path[0]["capture"][1] + row["telemetry"]["height"],
            wish=[0, 0, -1],
            phase="explore",
            turn=0,
            takeOff=False,
        )
        ref = parts(t, {"unit": [0, 0, -1], "limit": 0.1})
        x, y, _ = pose["body"]["position"]
        for label, shrink in reductions(t, ref):
            # At the plane of the jamb, test a symmetric box enclosing
            # the estimated offset from the ideal passage centre.
            w = abs(x) + ref["half"][0] - shrink
            h = abs(y - 1.12) + ref["half"][1] - shrink
            results.setdefault(label, []).append((w, h))
    tests = []
    for label, items in results.items():
        w, h = map(max, zip(*items, strict=True))
        tests.append({"name": f"passage-{label}-100", "half": [w, h, w], "move": 0.5})
    return frames, fixed, tests


def requirements(pictures):
    # A straight horizontal test with a 10 cm stopping distance, at the
    # measured ages and rates. No alternate bound goes into a guard.
    result = []
    for t, sweeps in pictures:
        if t["telemetry"]["flight"] != "flying" or not sweeps:
            continue
        aligned = dict(t, phase="explore", wish=[0, 0, -1], turn=0, takeOff=False)
        reference = parts(aligned, {"unit": [0, 0, -1], "limit": 0.1})
        observed = sweeps[0]
        for sample, name in [(reference, "straight"), (observed, "checked")]:
            x, y, _ = sample["half"]
            for stage, shrink in reductions(t, sample):
                result.append((name, stage, x - shrink, y - shrink))
    tests = []
    for name, stage in dict.fromkeys((a, b) for a, b, _, _ in result):
        group = [(x, y) for a, b, x, y in result if a == name and b == stage]
        for quantile in (0.5, 0.95, 1):
            x, y = [percentile(v, quantile) for v in zip(*group, strict=True)]
            tests.append(
                {
                    "name": f"{name}-{stage}-{int(quantile * 100)}",
                    "half": [x, y, x],
                    "move": 0.5,
                }
            )
    return tests
