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


def explain(path, output):
    version, arm, name = path.parts[-3:]
    label = {"version": version, "arm": arm, "home": int(name.split("-")[1])}
    ticks = [json.loads(t) for t in (path / "ticks.jsonl").open()]
    boxes = []
    images, matches, pred, pairs, band, closed, left = {}, {}, {}, {}, {}, {}, {}
    events = []
    status = "clear"
    active = {}
    files = {}
    depth_frames = set()
    for line in (path / "worker.log").open():
        if not line.startswith("ROOM_"):
            continue
        tag, *v = line.split()
        if tag == "ROOM_OBJECT":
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
                    closed.pop(k)
        elif tag == "ROOM_CELL" and v[-1] in ("active", "quote"):
            k = tuple(v[1:4])
            if k in closed:
                a = closed[k]
                a["scope"].add(v[-1])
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
    gaps = clear = pad = nwh = 0
    last = "launch"
    for row in ticks:
        status = active.get(stamp(row["time"]), status)
        if row["flight"] != "flying":
            continue
        if not row.get("returning"):
            gaps += status != "clear"
            clear += status == "clear"
            pad += status == "pad"
            nwh += row.get("reason") == "noWayHome"
        if row["i"] in starts:
            t = stamp(row.get("stamp", -1))
            a = images.get(t)
            if a:
                yaw, tilt = map(float, a[9:11])
                p = list(map(float, a[2:5]))
                dist = first_hit(p, [math.sin(yaw), 0, -math.cos(yaw)], walls)[0]
                info = {
                    "yaw": math.degrees(yaw),
                    "pitch": math.degrees(tilt),
                    "wall": dist,
                    "luma": float(a[11]),
                    "glare": a[12],
                }
            else:
                info = {}
            output["dips"].append(
                dict(
                    **label,
                    t=t,
                    now=row["time"],
                    confidence=row["confidence"],
                    previous=last,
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
        if scope and event["rays"] == 0:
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
                    )
                )
    first_return = next(
        (a for a in ticks if a.get("returning") and a.get("returnReason")), None
    )
    output["audit"].append(
        dict(
            **label,
            returnAt=first_return["time"] if first_return else "",
            why=first_return["returnReason"] if first_return else "",
            raw=100 * raw,
            sharp=100 * patch[5],
            observations=int(patch[1]),
            near=100 * patch[2] / patch[1],
            blur=100 * patch[3] / patch[1],
            clear=clear / 20,
            gap=gaps / 20,
            pad=pad / 20,
            noWayHome=nwh / 20,
            band=len(events),
            blocked=sum(bool(e["scope"]) for e in events),
            never=sum(bool(e["scope"]) and not e["rays"] for e in events),
        )
    )


def main(root):
    output = defaultdict(list)
    for path in sorted(root.glob("*/*/homes-*/outcome.json")):
        explain(path.parent, output)
    for name, rows in output.items():
        with (root / (name + ".csv")).open("w") as f:
            writer = csv.DictWriter(
                f, fieldnames=dict.fromkeys(k for row in rows for k in row)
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
