"""Read the frozen reachable-v1 score and verify the raw contact sheet."""

import csv
import json
import math
import sys
from collections import Counter
from pathlib import Path

from evidence import first_hit, rotate


def rates(values):
    """Nearest-rank degrees per second from absolute measured yaw rates."""
    ordered = sorted(values)
    if not ordered:
        return None, None
    return tuple(
        round(math.degrees(ordered[math.ceil(p * len(ordered)) - 1]), 2)
        for p in (0.5, 0.95)
    )


def target_class(point, boxes):
    x, y, z = point
    if abs(y) < 0.001:
        return "floor"
    for _, material, a, b in boxes:
        if a[0] <= x <= b[0] and a[2] <= z <= b[2] and abs(b[1] - y) < 1e-6:
            return "plant" if material == "turf" else "object"
    return "other"


def close_pairs(targets, boxes, poses):
    """Replay the two qualifying 4 Hz views of each static horizontal cell.
    Check totals against the original Swift scores before reporting losses.
    """
    first = {}
    pairs = {}
    remaining = set(targets)
    cosine = math.cos(math.pi / 12)
    for index, pose in enumerate(poses):
        origin = pose["position"]
        a, b, c = origin
        q = pose["rotation"]
        forward = rotate(q, [0, 0, -1])
        right = rotate(q, [1, 0, 0])
        up = rotate(q, [0, 1, 0])
        for p in tuple(remaining):
            x, y, z = a - p[0], b - p[1], c - p[2]
            d2 = x * x + y * y + z * z
            if d2 < 0.35**2 or d2 > 5.28 * y:
                continue
            depth = -(forward[0] * x + forward[1] * y + forward[2] * z)
            if (
                depth <= 0
                or abs(right[0] * x + right[1] * y + right[2] * z) * 0.55 >= 0.5 * depth
            ):
                continue
            if abs(up[0] * x + up[1] * y + up[2] * z) * 0.55 * 16 / 9 >= 0.5 * depth:
                continue
            length = math.sqrt(d2)
            if p in first:
                _, r = first[p]
                if r[0] * x + r[1] * y + r[2] * z > length * cosine:
                    continue
            if (
                first_hit((p[0], p[1] + 0.00001, p[2]), (x, y - 0.00001, z), boxes)[0]
                <= 1
            ):
                continue
            if p in first:
                pairs[p] = (first[p][0], index)
                remaining.remove(p)
            else:
                first[p] = (index, (x / length, y / length, z / length))
    return pairs


def explain(folder):
    targets = {}
    boxes = []
    yaw = []
    samples = blur = 0
    for line in (folder / "worker.log").read_text().splitlines():
        if line.startswith("ROOM_FEED "):
            *_, rate, _angular, visible, soft = line.split()
            yaw.append(float(rate))
            samples += int(visible)
            blur += int(soft)
        elif line.startswith("ROOM_TARGET "):
            _, x, y, z, stage = line.split()
            targets[float(x), float(y), float(z)] = stage
        elif line.startswith("ROOM_OBJECT "):
            _, i, material, *v = line.split()
            if int(i):
                boxes.append(
                    (int(i), material, list(map(float, v[:3])), list(map(float, v[3:])))
                )
    if not targets:
        return
    print(
        folder.name,
        "yaw deg/s p50 p95",
        rates(yaw),
        "above 1 deg/s",
        rates([v for v in yaw if v > math.radians(1)]),
        "close samples over 1px",
        blur,
        samples,
        "cell outcomes",
        dict(Counter((target_class(p, boxes), stage) for p, stage in targets.items())),
    )
    # The optional three-way mode 2 replay requires all three exports.
    if not (
        folder.parents[2] / "after" / "all" / folder.name / "score-poses.json"
    ).exists():
        return
    cases = {}
    for version in ["after", "surface", "finish"]:
        current = folder.parents[2] / version / "all" / folder.name
        if not (current / "score-poses.json").exists():
            continue
        poses = json.loads((current / "score-poses.json").read_text())
        if isinstance(poses, dict):  # ceilings.seal wraps arrays
            poses = poses["value"]
        pairs = close_pairs(targets, boxes, poses)
        expected = json.loads((current / "outcome.json").read_text())["reachable"][
            "room"
        ]["close"]
        if len(pairs) != expected["seen"] or len(targets) != expected["reachable"]:
            raise ValueError((version, folder, len(pairs), expected))
        cases[version] = pairs, poses
    if len(cases) != 3:
        return
    old, poses = cases["after"]
    lost = old.keys() - cases["surface"][0].keys()
    recovered = lost & cases["finish"][0].keys()
    print(
        folder.name,
        "old close pairs lost by 3 / recovered by 4",
        len(lost),
        len(recovered),
    )
    with (folder / "lost.csv").open("w", newline="") as f:
        out = csv.writer(f)
        out.writerow(
            [
                "x",
                "y",
                "z",
                "kind",
                "recovered",
                "first",
                "second",
                "first_pose",
                "second_pose",
            ]
        )
        for p in sorted(lost):
            a, b = old[p]
            out.writerow(
                [
                    *p,
                    target_class(p, boxes),
                    p in recovered,
                    a,
                    b,
                    json.dumps(poses[a]),
                    json.dumps(poses[b]),
                ]
            )


def survey(lines):
    """Audit only the surface prefix. Overview nodes are unique, graph nodes repeat."""
    score = handoff = None
    skips = Counter()
    missing = set(range(16))
    lost = set()
    stage = 1
    first = None
    rounds = []
    for line in lines:
        if line.startswith("ROOM_V1 "):
            score = float(line.split()[5])
        elif line.startswith("ROOM_CLOSE "):
            handoff = score
            break
        elif line.startswith("ROOM_SKIP "):
            _, _, *reason, node = line.split()
            skips[" ".join(reason)] += 1
            if stage == 1:
                lost.add(int(node))
        elif line.startswith("ROOM_END "):
            stage = int(line.split()[2]) + 1
        elif line.startswith("ROOM_PICTURE "):
            _, _, k, node, *_ = line.split()
            if int(k) == 1:
                missing.discard(int(node))
        elif line.startswith("ROOM_SURFACE "):
            rounds.append(line.split()[1:])
        if first is None and line.startswith(
            ("ROOM_SKIP ", "ROOM_REJECTIONS ", "ROOM_GAP ")
        ):
            first = line[:160]
    return {
        "score": score,
        "handoff": handoff,
        "first": first,
        "skips": dict(skips),
        "recovered": sorted(lost - missing),
        "missing": sorted(missing),
        "rounds": rounds,
    }


def compare_pairs(root):
    failed = []
    for n in (2, 6, 7, 1, 3, 4, 5, 8):
        row = {}
        for mode in ("surface", "finish"):
            folder = root / mode / "all" / f"homes-{n}"
            result = json.loads((folder / "outcome.json").read_text())
            scope = result["reachable"]["room"]
            row[mode] = scope["surface"]["score"]
            if not result["landed"] or result["contact"] or result["truncated"]:
                failed.append((n, mode, "flight"))
            audit = survey((folder / "worker.log").read_text().splitlines())
            print(n, mode, audit)
            if mode == "surface":
                row["surface_sheet"] = audit["score"]
            if mode == "finish":
                row["handoff"] = audit["handoff"]
                row["close"] = scope["close"]["score"]
        print("PAIR", n, row)
        # Compare the same accumulation order at each checkpoint. The
        # native judge subtracts remaining area, the sheet sums seen area.
        for point, reference in (("handoff", "surface_sheet"), ("finish", "surface")):
            if (
                row[point] is None
                or row[reference] is None
                or row[point] < row[reference]
            ):
                failed.append((n, point, "surface"))
    if failed:
        raise SystemExit(f"Room comparison failed {failed}")


def report(folder):
    result = json.loads((folder / "outcome.json").read_text())
    assert result["reachable"]["version"] == "reachable-v1"
    scope = result["reachable"]["room"]
    frames = []
    overview = []
    passes = []
    for line in (folder / "worker.log").read_text().splitlines():
        if line.startswith("ROOM_V1 "):
            frames.append(list(map(float, line.split()[1:])))
        if line.startswith("ROOM_PICTURE "):
            _, t, k, *_ = line.split()
            if int(k) == 1:
                overview.append(float(t))
        if frames and line.startswith("ROOM_END "):
            passes.append(
                (*line.split()[1:], *(round(x * 100, 2) for x in frames[-1][4:6]))
            )
    if not frames:
        print(folder, "no scored cameras")
        return
    _, n, _, blur, raw, sharp, _ = frames[-1]
    assert abs(raw - scope["surface"]["score"]) < 1e-6
    print(
        folder.parent.parent.name,
        folder.name,
        "overview",
        len(overview),
        round(max(overview, default=0), 2),
        "passes (s,pass,cumulative pictures,3D,sharp)",
        passes,
        "3D sharp coarse close blurred",
        *[
            round(100 * x, 2)
            for x in (
                raw,
                sharp,
                scope["coarse"]["score"],
                scope["close"]["score"],
                blur / max(n, 1),
            )
        ],
        "battery contact landed",
        result["remaining"],
        result["contact"],
        result["landed"],
    )


if __name__ == "__main__":
    root = Path(sys.argv[1])
    for n in range(1, 9):
        for path in sorted(root.glob(f"*/all/homes-{n}/outcome.json")):
            report(path.parent)
            if path.parents[2].name == "finish":
                explain(path.parent)
    if "--pairs" in sys.argv:
        compare_pairs(root)
