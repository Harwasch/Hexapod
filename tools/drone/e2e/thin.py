"""Offline physical clearance and approved command sweeps for simulated home batteries."""

import argparse
import itertools
import json
import math
import sys
from pathlib import Path

import position_notice
import exits
import wall_mode

HALF = (0.14, 0.06, 0.14)
MASK = (1 << 64) - 1


def noise(seed):
    """Simulated/World.swift Noise, including UInt64 wrapping."""
    while True:
        seed = (seed + 0x9E3779B97F4A7C15) & MASK
        x = ((seed ^ (seed >> 30)) * 0xBF58476D1CE4E5B9) & MASK
        x = ((x ^ (x >> 27)) * 0x94D049BB133111EB) & MASK
        yield ((x ^ (x >> 31)) >> 11) / (1 << 52) - 1


def objects(layout, seed, thin):
    """First three draws and brass AABBs from the thin simulator at ac443f9dc."""
    if layout not in range(8) or thin not in ("dark", "wall"):
        raise ValueError("Unknown layout or thin treatment")
    rng = noise(seed + layout)
    w = [2.6, 2.2, 3.2, 2.4, 2.8, 2.3, 3.1, 3.5][layout] + 0.15 * next(rng)
    d = [2.2, 3.2, 2.4, 2.0, 2.5, 2.6, 2.3, 3.1][layout] + 0.15 * next(rng)
    a, b = w - 1.12, d - 1.84
    boxes = {}
    for x in [a + 0.07, w - 0.27]:
        for z in [b + 0.06, b + 1.4]:
            boxes[f"leg{len(boxes) + 1}"] = ((x, 0, z), (x + 0.035, 0.74, z + 0.035))
    if layout != 7:
        h = 2.7 + 0.2 * next(rng)
        boxes["cord"] = ((a + 0.46, 1.91, b + 0.71), (a + 0.48, h, b + 0.73))
        if thin == "wall":
            boxes["pole"] = ((-0.415, 0, -1.115), (-0.385, h, -1.085))
    return boxes


def closest(a, b, box, margin=0):
    """Exact minimum along a tick chord. On each face interval squared gap is quadratic."""
    low, high = box
    edges = []
    cuts_at = {0.0, 1.0}
    for i, h in enumerate(HALF):
        left = low[i] - (h + margin) - a[i]
        right = high[i] + (h + margin) - a[i]
        delta = b[i] - a[i]
        edges.append((left, right, delta))
        if delta:
            cuts_at.update(t for t in (left / delta, right / delta) if 0 < t < 1)
    times = sorted(cuts_at)
    best = (math.inf, 0.0)
    for start, end in itertools.pairwise(times):
        mid = (start + end) * 0.5
        dot = norm = 0.0
        for left, right, delta in edges:
            if not left <= mid * delta <= right:
                dot += delta * (left if mid * delta < left else right)
                norm += delta * delta
        t = min(end, max(start, dot / norm)) if norm else start
        dist = math.hypot(
            *(
                max(0, left - delta * t, delta * t - right)
                for left, right, delta in edges
            )
        )
        best = min(best, (dist, t))
    return best


def cuts(a, b, box, margin):
    # Same closed slabs as SimBox.intersects, including tangencies.
    enter, leave = 0.0, 1.0
    for i, h in enumerate(HALF):
        left = box[0][i] - (h + margin) - a[i]
        right = box[1][i] + (h + margin) - a[i]
        delta = b[i] - a[i]
        if delta:
            t, u = sorted((left / delta, right / delta))
            enter, leave = max(enter, t), min(leave, u)
            if enter > leave:
                return False
        elif not left <= 0 <= right:
            return False
    return True


def receipts(seed):
    """Reproduce realistic Readings.swift timestamps only. Drop superseded replies."""
    rng = noise(seed ^ 0xA73C861AA484175F)
    for _ in range(4):
        next(rng)
    pending = []
    latest = (-1.0, 0.0)
    # The first source sample is at 10 ms, then every 50 ms. Tick 0 is at 250 ms.
    sample = 0
    tick = 0
    while True:
        now = 0.25 + 0.05 * tick
        while sample < tick + 5:
            source = 0.01 + 0.05 * sample
            drop, late = next(rng) < -0.97, next(rng) < -0.96
            delay = (
                0.040 + 0.015 * next(rng) + (0.22 + 0.10 * next(rng) if late else 0.0)
            )
            # yaw, three speed axes, height, two angles, gimbal and gauge
            for _ in range(9):
                next(rng)
            if not drop:
                pending.append((source, source + delay))
            sample += 1
        for packet in pending:
            if packet[1] <= now and packet[0] > latest[0]:
                latest = packet
        pending = [p for p in pending if p[1] > now]
        yield latest[1]
        tick += 1


def endpoint(t, yaw, received):
    """Sweep the physical command to a stop, never an unapproved explorer wish."""
    x, y, z = t["truth"]
    if t["action"] == "takeOff":
        return x, y + 1.32, z
    if t["flight"] != "flying" or t["action"] != "none":
        return None
    s = t["sticks"]
    r, u, f = 3 * s["right"], 0.8 * s["up"], 3 * s["forward"]
    speed = math.hypot(r, u, f)
    if not speed:
        return None
    age = t["time"] - min(t["stamp"], received)
    if not 0 <= age <= 0.5:
        raise ValueError("Invalid guard age on issued translation")
    k = 0.35 + age + speed / (2 * 1.2)
    c, s = math.cos(yaw), math.sin(yaw)
    return x + k * (c * r + s * f), y + k * u, z + k * (s * r - c * f)


def load(folder, name):
    return json.loads((folder / (name + ".json")).read_text())


def fixture(folder, meta, *, launch_half=1.4):
    mode = meta.get("tourRoute")
    route = load(folder, "route")
    if (
        mode not in ("clean", "dark", "wall")
        or route["mode"] != mode
        or load(folder, "tour-route") != mode
        or route["seed"] != meta["seed"]
        or len(route["stops"]) != meta["tourViews"]
        or [o["name"] for o in route["objects"]]
        != ([] if mode == "clean" else ["leg", "cord", "pole"])
    ):
        raise ValueError("Incomplete or mixed tour route")
    path = route["path"]
    for obj in route["objects"]:
        i = obj["segment"]
        box = obj["low"], obj["high"]
        if (
            not 0 <= i < len(path) - 1
            or not cuts(path[i], path[i + 1], box, 0.08)
            or any(cuts(a, b, box, 0) for a, b in itertools.pairwise(path))
            or all(
                box[0][j] <= launch_half and box[1][j] >= -launch_half for j in (0, 2)
            )
        ):
            raise ValueError("Invalid nominal route encounter")
    return route


def score(folder):
    meta = load(folder, "outcome")
    if "ceiling" in meta:
        raise ValueError("CEILING, not a result. Expected the original guard.")
    mode = load(folder, "thin")
    site = load(folder, "site")
    if meta["readings"] != "realistic":
        raise ValueError("The offline receipt clock requires realistic readings")
    boxes = objects(site["layout"], meta["seed"], mode)
    if "tourRoute" in meta:
        route = fixture(folder, meta)
        mode = "route-" + route["mode"]
        boxes = {"route-" + o["name"]: (o["low"], o["high"]) for o in route["objects"]}
    results = {
        k: {"box": box, "gap": math.inf, "body": [], "margin": []}
        for k, box in boxes.items()
    }
    report = {
        "seed": meta["seed"],
        "walls": wall_mode.read(folder),
        "thin": mode,
        "objects": results,
        "sweeps": 0,
        "commands": [],
        "yawChecks": 0,
        "clockChecks": 0,
    }
    lag = rate = yaw = 0.0
    angles = []
    timestamps = []
    clock = receipts(meta["seed"])
    prev = None
    with (folder / "ticks.jsonl").open() as stream:
        for i, line in enumerate(stream):
            t = json.loads(line)
            p = t["truth"]
            if (
                t["i"] != i
                or abs(t["time"] - (0.25 + 0.05 * i)) > 1e-7
                or len(p) != 3
                or not all(map(math.isfinite, p))
            ):
                raise ValueError(f"Invalid tick {i}")
            timestamps.append(next(clock))
            angles.append(yaw)
            if "n" in t:
                exposure = 2 * t["n"]
                if "pairedTime" in t:
                    if abs(timestamps[exposure + 1] - t["pairedTime"]) > 1e-7:
                        raise ValueError(f"Receiver clock mismatch at tick {i}")
                    report["clockChecks"] += 1
                if "exposureRotation" in t:
                    _, y, _, w = t["exposureRotation"]
                    error = math.remainder(
                        angles[exposure] + 2 * math.atan2(y, w), math.tau
                    )
                    if abs(error) > 1e-7:
                        raise ValueError(f"Heading mismatch at tick {i}")
                    report["yawChecks"] += 1
            # The harness drains outstanding exposures without applying decisions.
            applied = i < 20 * meta["requestedSeconds"] and (
                t["flight"] != "grounded" or t["time"] == meta.get("launch")
            )
            end = endpoint(t, yaw, timestamps[-1]) if applied else None
            if end is not None:
                report["sweeps"] += 1
                report["commands"].append(
                    {
                        "i": i,
                        "time": t["time"],
                        "action": t["action"],
                        "start": p,
                        "end": end,
                    }
                )
            for name, box in boxes.items():
                obj = results[name]
                gap, u = closest(prev["truth"] if prev else p, p, box)
                if gap < obj["gap"]:
                    obj.update(
                        gap=gap,
                        time=t["time"] - (1 - u) * 0.05 if prev else t["time"],
                        tick=i,
                    )
                if end is not None:
                    for key, margin in (("body", 0), ("margin", 0.08)):
                        if cuts(p, end, box, margin):
                            obj[key].append(i)
            # SimulatedDrone.move updates the turn filter at 100 Hz. A camera
            # quaternion at exposure gives an independent heading check.
            if t["flight"] == "flying" and t["action"] == "none":
                turn = t["sticks"]["turn"] if applied else 0.0
                for _ in range(5):
                    lag += (turn - lag) * (0.01 / 0.075)
                    rate += (lag - rate) * (0.01 / 0.12)
                    yaw += 0.01 * rate
            prev = t
    if prev is None:
        raise ValueError("No ticks")
    if "time" in meta and abs(prev["time"] - meta["time"]) > 1e-7:
        raise ValueError("Incomplete ticks")
    for key in ("body", "margin"):
        report[key] = sorted({i for obj in results.values() for i in obj[key]})
    return report


def report(root):
    folders = (
        [root]
        if (root / "ticks.jsonl").is_file()
        else sorted(p.parent for p in root.glob("*/ticks.jsonl"))
    )
    if not folders:
        raise ValueError(f"No ticks under {root}")
    lines = [
        "# Simulated thin object clearance",
        "",
        "Gaps use true positions and linear tick intervals. Cuts count issued translations through stopping, plus lift. Margin includes body hits. Neutral, turn-only and automatic landing are excluded.",
        "",
        "| Flight | Walls | Thin | Object | Gap m | Time s | Body | +8 cm | Sweeps |",
        "|---|---|---|---|---:|---:|---:|---:|---:|",
    ]
    totals = {"body": 0, "margin": 0, "sweeps": 0}
    good, bad = exits.split(folders)
    for folder in good:
        record = score(folder)
        totals["sweeps"] += record["sweeps"]
        for key in ("body", "margin"):
            totals[key] += len(record[key])
        path = folder / "thin-clearance.json"
        path.write_text(json.dumps(dict(record, positionWarning=position_notice.WARNING), indent=2, allow_nan=False) + "\n")
        for name, obj in record["objects"].items():
            lines.append(
                f"| [{folder.name}]({path.relative_to(root)}) | {record['walls']} | {record['thin']} | {name} | {obj['gap']:.5f} | {obj['time']:.3f} | {len(obj['body'])} | {len(obj['margin'])} | {record['sweeps']} |"
            )
    summary = len(lines) + 1
    lines += [
        "",
        f"Across {len(good)} flights, {totals['body']} of {totals['sweeps']} sweeps cut at least one object with the body and {totals['margin']} with the margin.",
        *exits.tables(folders),
    ]
    path = root / "thin-clearance.md"
    path.write_text(position_notice.markdown("\n".join(lines)) + "\n")
    print(position_notice.markdown("\n".join([str(path), *lines[summary:]])))
    return bool(bad)


def paired(root):
    """Require both 75 s cloud batches, including launches that did not finish."""
    expected = {f"home-{i}" for i in range(1, 19)}
    for mode in ("dark", "wall"):
        arm = root / mode
        if {p.parent.name for p in arm.glob("*/ticks.jsonl")} != expected:
            raise ValueError(f"Expected home-1 through home-18 at {arm}")
        if (arm / "refs.json").exists():
            refs = load(arm, "refs")
            if not refs["A"].startswith("1d917cd54") or not refs["S"].startswith(
                "ac443f9dc"
            ):
                raise ValueError(f"Different guard or simulator at {arm}")
        for name in expected:
            folder = arm / name
            exits.check(folder)
            meta = load(folder, "outcome")
            if (
                meta["seed"] != int(name.split("-")[1])
                or meta["requestedSeconds"] != 75
                or wall_mode.read(folder) != "own"
                or load(folder, "site")["layout"] != 1
                or load(folder, "thin") != mode
            ):
                raise ValueError(f"Wrong paired treatment at {folder}")

    rows = [
        "# Simulated thin obstacles · 18 paired homes",
        "",
        "Each cut count is a number of issued sweeps. The margin includes body cuts. The any row counts each command once.",
        "",
        "| Thin | Object | Smallest gap m | Flight | Body | +8 cm | Sweeps |",
        "|---|---|---:|---|---:|---:|---:|",
    ]
    for mode in ("dark", "wall"):
        arm = root / mode
        report(arm)
        data = [load(arm / f"home-{i}", "thin-clearance") for i in range(1, 19)]
        total = sum(d["sweeps"] for d in data)
        for name in [*data[0]["objects"], "any"]:

            def selected(d, key=name):
                return d if key == "any" else d["objects"][key]

            body = sum(len(selected(d)["body"]) for d in data)
            margin = sum(len(selected(d)["margin"]) for d in data)
            gap, seed = min(
                (o["gap"], d["seed"])
                for d in data
                for k, o in d["objects"].items()
                if name in ("any", k)
            )
            rows.append(
                f"| {mode} | {name} | {gap:.5f} | [home-{seed}]({mode}/home-{seed}/thin-clearance.json) | {body} | {margin} | {total} |"
            )
    path = root / "thin-pairs.md"
    path.write_text(position_notice.markdown("\n".join(rows)) + "\n")
    print(path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("roots", nargs="+", type=Path)
    parser.add_argument(
        "--paired",
        action="store_true",
        help="Root containing dark and wall, each with home-1 through home-18",
    )
    args = parser.parse_args()
    failed = False
    for directory in args.roots:
        if args.paired:
            paired(directory)
        else:
            failed |= report(directory)
    sys.exit(failed)
