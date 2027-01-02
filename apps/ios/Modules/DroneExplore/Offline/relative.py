"""Diagnostic replay only. Read the room-plan4 archives, never issue proof."""

import csv
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path

from evidence import rotate

AGES = (0.25, 0.5, 1, 2)
CASES = ("today", "relative", "half", "both")


def logs(root):
    for run, version in (("v1", "baseline"), ("v3", "after")):
        for path in sorted((root / run / version).glob("*/homes-*")):
            if (path / "ticks.jsonl").exists():
                yield (version, path.parent.name, path.name[-1]), path


def frames(path):
    segment = 0
    last = -1
    poses = {}
    with (path / "ticks.jsonl").open() as f:
        for row in map(json.loads, f):
            stamp = round(row["stamp"], 6)
            if row["lock"] and row.get("n") is None:
                continue
            if not (row["lock"] and row["cameraLock"] and row.get("cameraResidual")):
                segment += 1
                continue
            if stamp == last:
                continue
            if stamp < last or stamp - last > 0.25:
                segment += 1
            last = stamp
            poses[stamp] = (segment, row)
    return poses


def quantiles(values):
    values = sorted(values)
    return [values[math.ceil(len(values) * p) - 1] for p in (0.5, 0.95, 1)]


def measurements(runs):
    drift = defaultdict(list)
    angles = []
    for key, poses in runs.items():
        recent = []
        for stamp, (seg, t) in poses.items():
            if key[1] != "real":
                continue
            dot = abs(
                sum(a * b for a, b in zip(t["trackedRotation"], t["exposureRotation"]))
            )
            angles.append(2 * math.acos(min(1, dot)))
            e = t["cameraResidual"]
            recent = [r for r in recent if r[1] == seg and stamp - r[0] <= 2.000001]
            for when, _, old in recent:
                delta = math.dist(old, e)
                for age in AGES:
                    if stamp - when <= age + 1e-6:
                        drift[age].append(delta)
            recent.append((stamp, seg, e))
    limits = {}
    for age in AGES:
        vals = quantiles(drift[age])
        limits[age] = [*vals, math.ceil(100 * vals[-1]) / 100]
        print(
            "cm",
            age,
            len(drift[age]),
            *[round(100 * x, 4) for x in vals],
            "cap",
            limits[age][-1] * 100,
        )
    print(
        "degrees", len(angles), *[round(math.degrees(x), 4) for x in quantiles(angles)]
    )
    return limits, math.radians(math.ceil(10 * math.degrees(max(angles))) / 10)


def key(row):
    return (float(row["t"]), tuple(map(int, row["cell"].split())))


def load_rows(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def cell(p, u, s):
    return tuple(math.floor((a + b * s) / 0.16) for a, b in zip(p, u))


def charges(case, b, r, d, cap, angle, now):
    """Leave the current box intact. What remains of the joint charge?"""
    if case in ("relative", "both"):
        b = min(b, max(0, cap + 2 * d * math.sin(angle / 2) - now))
    return b + (1 if case in ("half", "both") else 2) * r * d


def replay(p, u, d, half):
    yield cell(p, u, d)
    s = max(0, d - half)
    while s <= d + half:
        yield cell(p, u, s)
        s += 0.08


def geometry(poses, path, events):
    bands = {}
    pairs = defaultdict(dict)
    gaps = defaultdict(list)
    times = {t for t, k in events}
    with (path / "worker.log").open() as f:
        for line in f:
            if not line.startswith(
                (
                    "ROOM_BAND ",
                    "ROOM_PAIR ",
                    "ROOM_CELL ",
                    "ROOM_CLEAR ",
                    "ROOM_CORRIDOR ",
                    "ROOM_REPEAT ",
                )
            ):
                continue
            tag, t, *v = line.split()
            t = round(float(t), 6)
            if tag == "ROOM_PAIR":
                if t in times:
                    pairs[t][int(v[0]), int(v[1])] = float(v[6])
            elif tag == "ROOM_BAND":
                if t in times:
                    bands[t] = list(map(float, v[7:12]))
            elif tag == "ROOM_REPEAT":
                gaps[round(poses[t][1]["time"], 6) if t in poses else t].append(
                    (tag, tuple(map(int, v[:3])), t)
                )
            elif v[-1] in ("quote", "active"):
                gaps[t].append((v[-1], tag, v))
    rays = defaultdict(list)
    for t, b in bands.items():
        bound, relative, *p = b
        pose = poses[t][1]
        assert math.dist(p, pose["estimate"]) < 1e-5
        for (x, y), depth in pairs[t].items():
            direction = rotate(
                pose["trackedRotation"],
                [
                    ((x + 0.5) / 64 - 0.5) / 0.55,
                    (0.5 - (y + 0.5) / 36) / (0.55 * 16 / 9),
                    -1,
                ],
            )
            norm = math.hypot(*direction)
            d = norm * depth
            if d > 12 or d <= 0:
                continue
            u = [a / norm for a in direction]
            rays[t].append((p, u, d, bound, relative))
    return rays, gaps


def retained(sources, case, cap, angle, now):
    result = set()
    for p, u, d, b, r in sources:
        band = charges(case, b, r, d, cap, angle, now)
        result.update(replay(p, u, d, band))
    return result


def archive(root):
    rows = defaultdict(dict)
    depth = root.parent / "depth" / "room-plan4"
    for row in load_rows(depth / "depth.csv"):
        rows[row["version"], row["arm"], row["home"]][key(row)] = row
    for r in load_rows(depth / "rays.csv"):
        if r["case"] == "exposure":
            rows[r["version"], r["arm"], r["home"]][key(r)]["through"] = r
    return rows


def replay_case(
    run,
    poses,
    events,
    rays,
    gaps,
    ticks,
    changes,
    original,
    limits,
    angle,
    name_tag,
    case,
    rank,
    widths,
    detail,
):
    stats = Counter()
    cache = {}

    def context(t, tick):
        latest = round(tick["stamp"], 6)
        age = tick["time"] - t
        if (
            case in ("relative", "both")
            and tick["lock"]
            and latest in poses
            and poses[t][0] == poses[latest][0]
            and 0 <= age <= 2
            and tick["bound"] >= 0.08
        ):
            return limits[1 if age <= 1 else 2][rank], 0.08
        return math.inf, 0

    def blocked(t, k, tick):
        cap, now = context(t, tick)
        index = t, cap
        if index not in cache:
            cache[index] = retained(rays[t], case, cap, angle, now)
        return k in cache[index]

    cells = set()
    for (t, k), e in events.items():
        tick = poses[t][1]
        b, r, d = map(float, (e["bound"], e["relative"], e["range"]))
        cap, now = context(t, tick)
        w = charges(case, b, r, d, cap, angle, now)
        widths[name_tag].append(w)
        kept = blocked(t, k, tick)
        if case == "today":
            assert kept and abs(w - float(e["band"])) < 1e-5
        if kept:
            cells.add(k)
        stats["closures"] += kept
        detail.append((*run, t, e["cell"], name_tag, round(w, 6), int(kept)))
        if e["scope"]:
            q = ticks[round(float(e["blocked"]), 6)]
            at_query = blocked(t, k, q)
            stats["pad" if e["pad"] == "True" else e["scope"]] += at_query
            if run[0] == "baseline" and e["rays"] == "0":
                ray = e["through"]
                distance = float(ray["range_m"])
                change = (
                    b
                    + 2 * r * distance
                    - charges(case, b, r, distance, cap, angle, now)
                )
                stats["no" + run[-1]] += float(ray["margin"]) + change <= 0
    stats["cells"] = len(cells)
    live = {}
    repeats = defaultdict(list)
    sets = {"active": set(), "quote": set()}
    for time, tick in ticks.items():
        for t, k in changes[time]:
            live[k] = t
            repeats.pop(k, None)
        for change in gaps[time]:
            if change[0] == "ROOM_REPEAT":
                repeats[change[1]].append(change[2])
                continue
            kind, tag, v = change
            if tag == "ROOM_CORRIDOR":
                continue
            k = tuple(map(int, v[:3]))
            if tag == "ROOM_CELL":
                sets[kind].add(k)
            else:
                sets[kind].discard(k)
        name = "return" if tick["reason"] == "noWayHome" else tick.get("searchReason")
        if name in ("pad", "current", "route", "return"):
            keys = sets["quote" if name == "return" else "active"]
            if not keys or any(
                k not in live or blocked(live[k], k, tick) for k in keys
            ):
                stats[name + "_ticks"] += 1
            elif any(repeats[k] for k in keys):
                stats[name + "_ticks"] += 1

                # Optimistic alternative. Treat a repeat as band-only
                # only where a logged stereo sample explains it.
                def still_closed(k, t, tick=tick):
                    if t not in rays or blocked(t, k, tick):
                        return True
                    if t not in original:
                        original[t] = retained(rays[t], "today", 0, 0, 0)
                    return k not in original[t]

                if not any(still_closed(k, t) for k in keys for t in repeats[k]):
                    stats[name + "_optimistic_saved"] += 1
    return stats


def study(root, out):
    paths = dict(logs(root))
    runs = {k: frames(v) for k, v in paths.items()}
    limits, angle = measurements(runs)
    rows = archive(root)
    totals = defaultdict(Counter)
    widths = defaultdict(list)
    detail = []
    for run, poses in runs.items():
        events = rows[run]
        rays, gaps = geometry(poses, paths[run], events)
        ticks = {
            round(r["time"], 6): r
            for r in map(
                json.loads, (paths[run] / "ticks.jsonl").read_text().splitlines()
            )
        }
        changes = defaultdict(list)
        for t, k in events:
            changes[round(poses[t][1]["time"], 6)].append((t, k))
        original = {}
        for name_tag, case, rank in [
            *((c, c, -1) for c in CASES),
            ("p50", "relative", 0),
            ("p95", "relative", 1),
            ("max", "relative", 2),
        ]:
            stats = replay_case(
                run,
                poses,
                events,
                rays,
                gaps,
                ticks,
                changes,
                original,
                limits,
                angle,
                name_tag,
                case,
                rank,
                widths,
                detail,
            )
            totals[name_tag].update(stats)
            if case in ("today", "both"):
                print(run, case, dict(stats))
    for name_tag, s in totals.items():
        print(
            name_tag,
            "bands cm",
            *[round(100 * x, 2) for x in quantiles(widths[name_tag])],
            dict(s),
        )
    with out.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(
            ["version", "arm", "home", "t", "cell", "case", "half_m", "closed"]
        )
        writer.writerows(detail)


if __name__ == "__main__":
    study(Path(sys.argv[1]), Path(sys.argv[2]))
