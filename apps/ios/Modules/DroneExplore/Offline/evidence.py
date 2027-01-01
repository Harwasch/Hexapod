"""Read-only diagnostics for the static, flat homes in the room comparison."""

import csv
import json
import math
import sys
from collections import defaultdict
from pathlib import Path


def rotate(q, d):
    def cross(a, b):
        return [a[i - 2] * b[i - 1] - a[i - 1] * b[i - 2] for i in range(3)]

    # Use just the vector part of the quaternion.
    v = cross(q[:3], d)
    return [d[i] + 2 * (q[3] * v[i] + c) for i, c in enumerate(cross(q[:3], v))]


def first_hit(p, d, boxes):
    hit = (math.inf, -1, "sky")
    for index, material, low, high in boxes:
        enter, leave = 0.0, hit[0]
        for a, u, b, c in zip(p, d, low, high):
            if abs(u) < 1e-10:
                if not b <= a <= c:
                    break
            else:
                s, t = (b - a) / u, (c - a) / u
                enter, leave = max(enter, min(s, t)), min(leave, max(s, t))
                if enter > leave:
                    break
        else:
            if enter < hit[0]:
                hit = enter, index, material
    return hit


def through(p, c, boxes, bound, relative):
    """Ideal centred ray. Positive slack is necessary for this ray, never proof."""
    distance = math.dist(p, c)
    u = [(a - b) / distance for a, b in zip(c, p)]
    r, index, _ = first_hit(p, u, boxes)
    slack = r * (1 - 2 * relative) - bound - distance if r <= 12 else -math.inf
    return (
        slack,
        r,
        index,
        math.degrees(math.atan2(u[0], -u[2])),
        math.degrees(math.asin(u[1])),
    )


def floor_limit(origin, cell, b, r):
    """Upper bound for *any* ray that crosses the 8 cm inscribed sphere.

    The highest tangent to the sphere maximises true floor range. At
    tangency the projection of its centre along the ray is also shortest.
    An intervening object only shortens the prefix. Errors held fixed.
    """
    d = math.dist(origin, cell)
    if d <= 0.08 or origin[1] <= cell[1] + 0.08:
        return math.inf
    angle = math.asin((origin[1] - cell[1]) / d) - math.asin(0.08 / d)
    far = origin[1] / math.sin(angle)
    return far * (1 - 2 * r) - b - math.sqrt(d * d - 0.08**2)


def framed(origin, q, target):
    x, y, z = rotate(
        [-q[0], -q[1], -q[2], q[3]], [u - v for u, v in zip(target, origin)]
    )
    return abs(x) * 0.55 < -z * 0.5 and abs(y) * 0.55 * 16 / 9 < -z * 0.5


def chances(records, boxes, cell, t, b, r):
    # Retain the original errors for the geometric counterfactual.
    # The image actually has some depth. This does not guarantee a pair
    # at this particular pixel or a successful vote through the sphere.
    good = visible = 0
    first = ""
    for when, p, q in records:
        if when <= t or not framed(p, q, cell):
            continue
        visible += 1
        if through(p, cell, boxes, b, r)[0] > 0:
            good += 1
            if first == "":
                first = when
    return visible, good, first


def dips(ticks):
    weak = False
    for row in ticks:
        if row["flight"] != "flying":
            continue
        down = row.get("confidence", 0) < 0.75
        if not weak and down:
            yield row
        weak = down


def stamp(v):
    return round(float(v), 6)


def lines(path):
    with path.open() as stream:
        yield from stream


def explain(path, output):
    version, arm, name = path.parts[-3:]
    label = {"version": version, "arm": arm, "home": int(name.split("-")[1])}
    ticks = [json.loads(t) for t in lines(path / "ticks.jsonl")]
    boxes = []
    offers, looks = [], []
    images, matches, pred, pairs, band, closed, left = {}, {}, {}, {}, {}, {}, {}
    events = []
    status = "clear"
    active = {}
    files = {}
    depth_frames = set()
    for line in lines(path / "worker.log"):
        if not line.startswith("ROOM_"):
            continue
        tag, *v = line.split()
        if tag == "ROOM_OFFER":
            offers.append(line.strip())
        elif tag in ("ROOM_JOINT", "ROOM_ALSO"):
            looks.append((tag, stamp(v[0]), tuple(v[1:4])))
        elif tag == "ROOM_OBJECT":
            boxes.append(
                (int(v[0]), v[1], list(map(float, v[2:5])), list(map(float, v[5:])))
            )
        elif tag == "ROOM_DEPTH" and int(v[2]) > 0:
            depth_frames.add(stamp(v[1]))
        elif tag == "ROOM_FILE":
            files[int(v[0])] = float(v[1])
        elif tag == "ROOM_IMAGE":
            images[stamp(v[0])] = v
        elif tag == "ROOM_MATCH":
            matches[stamp(v[0])] = v[1:]
        elif tag == "ROOM_PRED":
            pred[stamp(v[0])] = v[1:]
        elif tag == "ROOM_PAIR":
            pairs[stamp(v[0]), *v[1:3]] = list(map(float, v[3:]))
        elif tag == "ROOM_BAND":
            band[stamp(v[0]), tuple(v[1:4])] = v[4:]
        elif tag == "ROOM_VOTE":
            k = tuple(v[1:4])
            closed.pop(k, None)
            if v[4:6] == ["band", "free"]:
                t = stamp(v[0])
                if (t, k) in band:
                    a = {"t": t, "k": k, "rays": 0, "scope": set()}
                    events.append(a)
                    closed[k] = a
        elif tag == "ROOM_REPEAT":
            k = tuple(v[1:4])
            if k in closed:
                a = closed[k]
                a["repeat"] = a.get("repeat", 0) + 1
                a["mixed"] = a.get("mixed", 0) + int(v[4] == "true")
        elif tag == "ROOM_RAY":
            k = tuple(v[1:4])
            if k in closed:
                closed[k]["rays"] += 1
                if v[4] == "free":
                    closed[k]["reopened"] = float(v[0])
                    closed.pop(k)
        elif tag == "ROOM_CELL" and v[-1] in ("active", "quote"):
            k = tuple(v[1:4])
            if k in closed:
                a = closed[k]
                a["scope"].add(v[-1])
                if v[5] == "pad" and v[-1] == "active":
                    a["pad"] = True
                a.setdefault("gap", float(v[0]))
        elif tag == "ROOM_CORRIDOR" and v[-1] == "active":
            active[stamp(v[0])] = v[1]
        elif tag == "ROOM_PATCH":
            patch = list(map(float, v))
        elif tag == "ROOM_SCORE":
            raw = float(v[1])
        elif tag == "ROOM_LEFT":
            left[v[1]] = list(map(float, v[2:]))
    if abs(patch[4] - raw) > 1e-6:
        raise ValueError((path, patch, raw))
    for kind, (zero, one, soft, both) in left.items():
        output["surfaces"].append(
            dict(
                **label,
                kind=kind,
                unseen=zero,
                oneBearing=one,
                softOnly=soft,
                paired=both,
            )
        )
    walls = [b for b in boxes if b[3][1] - b[2][1] >= 1.75 and b[2][1] == 0]
    airborne = {t["i"] for t in ticks if t["flight"] == "flying" and not t["returning"]}
    for n in sorted({int(a[1]) for a in images.values()} & files.keys()):
        if 2 * n in airborne:
            assert 0 <= files[n] <= 1
            output["file"].append(dict(**label, n=n, maxPixels=files[n]))
    starts = {t["i"] for t in dips(ticks)}
    weak = set()
    tasks = {v["i"]: v.get("searchReason") for v in ticks}
    gaps = clear = pad = nwh = 0
    last = "launch"
    for row in ticks:
        status = active.get(stamp(row["time"]), status)
        if row["flight"] != "flying":
            continue
        if not row.get("returning") and row is not ticks[-1]:
            gaps += status != "clear"
            clear += status == "clear"
            pad += status == "pad"
            nwh += row.get("reason") == "noWayHome"
        t = stamp(row.get("stamp") or -1)
        onset = row["i"] in starts
        if onset or (row["confidence"] < 0.75 and t not in weak):
            weak.add(t)
            a = images.get(t)
            if a:
                yaw, tilt = map(float, a[9:11])
                p = list(map(float, a[2:5]))
                dist = first_hit(p, [math.sin(yaw), 0, -math.cos(yaw)], walls)[0]
                optical, idx, material = first_hit(
                    p, rotate(list(map(float, a[5:9])), [0, 0, -1]), boxes
                )
                info = {
                    "aim": tasks.get(int(a[1]) * 2 - 1),
                    "centre": material,
                    "object": idx,
                    "range": optical,
                    "yaw": math.degrees(yaw),
                    "pitch": math.degrees(tilt),
                    "wall": dist,
                    "luma": float(a[11]),
                    "glare": a[12],
                }
            else:
                info = {}
            match = matches.get(t)
            cap = "lost"
            if match:
                _, support, cells, _, _, error, _, confidence = map(float, match)
                limits = {
                    "quality": 0.96,
                    "support": support / 50,
                    "regions": cells / 8,
                    "position": 0.05 / max(error, 1e-12),
                }
                cap = (
                    min(limits, key=limits.get)
                    if abs(confidence - row["confidence"]) < 1e-5
                    else "other"
                )
            output["weak"].append(
                dict(
                    **label,
                    t=t,
                    now=row["time"],
                    confidence=row["confidence"],
                    previous=last,
                    onset=onset,
                    cap=cap,
                    returning=row.get("returning"),
                    **info,
                    **dict(
                        zip(
                            [
                                "count",
                                "support",
                                "cells",
                                "detail",
                                "quality",
                                "error",
                                "rms",
                                "computed",
                            ],
                            matches.get(t, []),
                        )
                    ),
                    **dict(zip(["predicted", "bins"], pred.get(t, []))),
                )
            )
            if onset:
                output["dips"].append(output["weak"][-1])
        last = row.get("searchReason")
    times = {
        stamp(v.get("stamp") or -1)
        for v in ticks
        if v["flight"] == "flying" and not v["returning"]
    }
    records = [
        (t, list(map(float, row[2:5])), list(map(float, row[5:9])))
        for t, row in images.items()
        if t in times and t in depth_frames
    ]
    for event in events:
        t, k = event["t"], event["k"]
        x, y, z, d, b, r, *_ = band[t, k]
        b, r = float(b), float(r)
        pair = pairs[t, x, y]
        if abs(pair[4] - float(z)) > 0.0001:
            raise ValueError((pair, z))
        a = images[t]
        p = list(map(float, a[2:5]))
        q = list(map(float, a[5:9]))
        ray = rotate(
            q,
            [
                ((int(x) + 0.5) / 64 - 0.5) / 0.55,
                (0.5 - (int(y) + 0.5) / 36) / (0.55 * 16 / 9),
                -1,
            ],
        )
        actual, index, material = first_hit(p, ray, boxes)
        c = [(int(u) + 0.5) * 0.16 for u in k]
        scope = "+".join(sorted(event["scope"]))
        summary = dict(
            **label,
            t=t,
            cell=" ".join(k),
            rays=event["rays"],
            repeats=event.get("repeat", 0),
            mixed=event.get("mixed", 0),
            scope=scope,
            pad=event.get("pad", False),
            reopened=event.get("reopened", ""),
            blocked=event.get("gap"),
            gx=x,
            gy=y,
            **dict(
                zip(
                    [
                        "far_m",
                        "near_m",
                        "far_s",
                        "near_s",
                        "z",
                        "common",
                        "translation",
                        "pixel",
                        "disagreement",
                        "sigma",
                        "u",
                        "v",
                    ],
                    pair,
                )
            ),
            bound=b,
            relative=r,
            range=float(d),
            band=b + 2 * r * float(d),
            actual_z=actual,
            object=index,
            material=material,
        )
        output["depth"].append(summary)
        if scope:
            summary["framed"], summary["possible"], summary["first"] = chances(
                records, boxes, c, t, b, r
            )
            for case, origin in [
                ("exposure", p),
                ("higher", [p[0], p[1] + 0.16, p[2]]),
                ("farther", [p[0] - 0.32, p[1], p[2] + 0.32]),
            ]:
                margin, range_m, hit, yaw, tilt = through(origin, c, boxes, b, r)
                output["rays"].append(
                    dict(
                        **label,
                        t=t,
                        cell=summary["cell"],
                        case=case,
                        x=origin[0],
                        y=origin[1],
                        z=origin[2],
                        yaw=yaw,
                        pitch=tilt,
                        hit=hit,
                        range_m=range_m,
                        margin=margin,
                        upper=floor_limit(origin, c, b, r),
                    )
                )
    planned = offers[0] if offers else ""
    leg = []
    if offers:
        start = float(offers[0].split()[1])
        until = min(
            start + 6, float(offers[1].split()[1]) if len(offers) > 1 else math.inf
        )
        leg = [
            v["truth"]
            for v in ticks
            if start <= v["time"] < until and not v.get("returning")
        ]
    capture_times = {v["i"]: stamp(v["time"]) for v in ticks}
    confidence = {stamp(v.get("stamp") or -1): v["confidence"] for v in reversed(ticks)}
    for j, (tag, when, key) in enumerate(looks):
        until = min(when + 2.5, looks[j + 1][1] if j + 1 < len(looks) else math.inf)
        c = [(int(x) + 0.5) * 0.16 for x in key]
        seen = [
            t
            for t, row in images.items()
            if when < capture_times[2 * int(row[1])] <= until
            and t in times
            and framed(list(map(float, row[2:5])), list(map(float, row[5:9])), c)
        ]
        locked = [t for t in seen if confidence[t] >= 0.75]

        votes = [
            v
            for v in events
            if v["k"] == key and v["t"] <= when and v.get("reopened", math.inf) > when
        ]
        output["looks"].append(
            dict(
                **label,
                kind=tag,
                t=when,
                cell=" ".join(key),
                framed=len(seen),
                qualified=len(locked),
                withDepth=sum(t in depth_frames for t in locked),
                band=votes[-1]["t"] if votes else "",
                reopened=votes[-1].get("reopened", "") if votes else "",
            )
        )
    first_return = next(
        (a for a in ticks if a.get("returning") and a.get("returnReason")), None
    )
    output["audit"].append(
        dict(
            **label,
            offer=planned,
            peakY=max((p[1] for p in leg), default=""),
            peakRadius=max((math.hypot(p[0], p[2]) for p in leg), default=""),
            firstPad=next((k for k, v in active.items() if v == "pad"), ""),
            joint=sum(t == "ROOM_JOINT" for t, _, _ in looks),
            also=sum(t == "ROOM_ALSO" for t, _, _ in looks),
            returnAt=first_return["time"] if first_return else "",
            why=first_return["returnReason"] if first_return else "",
            raw=100 * raw,
            accepted=sum(
                2 * n in airborne
                for n in {int(a[1]) for a in images.values()} & files.keys()
            ),
            sharp=100 * patch[5],
            observations=int(patch[1]),
            near=100 * patch[2] / patch[1],
            blur=100 * patch[3] / patch[1],
            clear=clear / 20,
            gap=gaps / 20,
            pad=pad / 20,
            surveyNoWayHome=nwh / 20,
            returnNoWayHome=sum(
                bool(v.get("returning"))
                and v["flight"] == "flying"
                and v["reason"] == "noWayHome"
                for v in ticks[:-1]
            )
            / 20,
            band=len(events),
            blocked=sum(bool(e["scope"]) for e in events),
            never=sum(bool(e["scope"]) and not e["rays"] for e in events),
        )
    )


def main(root):
    output = defaultdict(list)
    for path in sorted(root.glob("*/*/homes-*/outcome.json")):
        explain(path.parent, output)
    output["closures"] = [a for a in output["depth"] if a["scope"]]
    for name, rows in output.items():
        if not rows:
            continue
        with (root / (name + ".csv")).open("w") as f:
            writer = csv.DictWriter(
                f,
                lineterminator="\n",
                fieldnames=dict.fromkeys(k for row in rows for k in row),
            )
            writer.writeheader()
            for row in rows:
                writer.writerow(
                    {
                        k: round(v, 7) if isinstance(v, float) else v
                        for k, v in row.items()
                    }
                )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
