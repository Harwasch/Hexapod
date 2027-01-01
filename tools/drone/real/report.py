"""Aggregate the independent comparisons, preserving picture-level counts."""

import csv
import sys
from collections import Counter
from pathlib import Path

if not sys.flags.isolated:
    raise SystemExit("use -I")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np

import build
import compose
import fetch
import phone
import tum

OUT = build.OUT / "audit"
SIX = [s for s in fetch.SIZES if s not in ("1_desk2", "1_floor")]
SCENES = ["home", "factory", "ranch"]
MODES = [
    "feed-rgbd-helpers",
    "feed-rgbd-none",
    "feed-rgbd-speed",
    "feed-rgb-helpers",
    "whole-feed-rgbd-helpers",
    "whole-feed-rgb-helpers",
]


def read(folder, stem):
    with (folder / (stem + ".csv")).open() as stream:
        return list(csv.DictReader(stream))


def numbers(rows, key):
    return np.array([float(row[key]) for row in rows])


def finite_median(values):
    available = values[np.isfinite(values)]
    return np.median(available) if len(available) else np.nan


def stretches(mask, n=5):
    result = mask.copy()
    for a, b in np.flatnonzero(np.diff(np.r_[False, mask, False])).reshape(-1, 2):
        if b - a < n:
            result[a:b] = False
    return result


def availability(seq, whole, rows):
    root = tum.TUM / seq
    t = np.array(sorted(float(f.stem) for f in (root / "rgb").glob("*.png")))
    table = np.loadtxt(root / "groundtruth.txt")
    epoch = t[0] - 1
    table[:, 0] -= epoch
    t -= epoch
    _, test = phone.split(t, whole)
    at = t[test][tum.cadence(t[test])]
    np.testing.assert_allclose(at, numbers(rows, "t"), atol=1e-7, rtol=0)
    return tum.pose_table(table, at)[2], np.isfinite(
        phone.packets(table, at + tum.LAG, 0)[:, 1]
    )


def summary(rows, seq, mode):
    valid = numbers(rows, "valid") > 0
    helper = numbers(rows, "helper") > 0
    cause = Counter(x["cause"] for x in rows)
    lock = numbers(rows, "lock") > 0
    seen = numbers(rows, "covered") >= 0.20
    pace = numbers(rows, "pace") > 0
    correct = numbers(rows, "correct") > 0
    found = numbers(rows, "registered") > 0
    errors = numbers(rows, "metres")
    near = correct & ~lock
    paired = numbers(rows, "paired") > 0
    result = {
        "seq": seq,
        "mode": mode,
        "frames": len(rows),
        "lock": sum(lock),
        "covered": sum(seen),
        "conditional": sum(seen & lock),
        **{x: cause[x] for x in ["a", "b", "c", "d", "e", "unknown"]},
        "pace": sum(pace),
        "pace_lock": sum(pace & lock),
        "registered": sum(found),
        "registered_scored": sum(found & np.isfinite(errors)),
        "correct": sum(correct),
        "extra": sum(near),
        "extra_covered": sum(near & seen),
        "extra_median_cm": np.median(errors[near]) * 100 if near.any() else np.nan,
        "extra_p95_cm": np.quantile(errors[near], 0.95) * 100 if near.any() else np.nan,
        "both": sum(correct & lock),
        "truth": sum(valid),
        "packet_available": sum(helper),
        "both_inputs": sum(valid & helper),
        "both_lock": sum(valid & helper & lock),
        "no_truth_miss": sum(~valid & ~lock),
        "limited_depth_miss": sum(valid & ~lock & (numbers(rows, "observed") < 0.20)),
        "paired": sum(paired),
        "pair_gain": sum(~paired & lock) if mode.startswith("whole-feed-rgbd") else 0,
        "pair_loss": sum(paired & ~lock) if mode.startswith("whole-feed-rgbd") else 0,
    }
    if sum(result[k] for k in ["lock", "a", "b", "c", "d", "e", "unknown"]) != len(
        rows
    ):
        raise ValueError("lost frames")
    return result


def pictures(folder):
    detail = []
    checks = []
    bycause = []
    maxima = np.loadtxt(OUT / "limits.txt").max(0)
    for mode in MODES:
        allrows = []
        for seq in fetch.SIZES:
            rows = read(folder, seq + "-" + mode)
            speed = numbers(rows, "speed")
            rate = numbers(rows, "rate")
            pace = stretches((speed <= maxima[0]) & (rate <= maxima[1]))
            whole = mode.startswith("whole-")
            controls = (
                read(folder, seq + "-paired") if whole else read(OUT, seq + "-colmap")
            )
            valid, helper = availability(seq, whole, rows)
            for row, c, within, v, h in zip(
                rows, controls, pace, valid, helper, strict=True
            ):
                if whole:
                    if c["t"] != row["t"]:
                        raise ValueError("unpaired")
                elif c["i"] != row["i"]:
                    raise ValueError("unpaired")
                e = float(c.get("metres", "nan"))
                r = float(c.get("degrees", "nan"))
                row.update(
                    seq=seq,
                    pace=int(within),
                    valid=int(v),
                    helper=int(h),
                    metres=e,
                    degrees=r,
                    registered=int(float(c.get("inliers", 0)) >= 8),
                    correct=int(e <= 0.2 and r <= 5),
                    paired=int(c.get("lock", 0)),
                )
            if not whole and mode == "feed-rgbd-helpers":
                build.dump(folder / (seq + "-joint.csv"), rows)
            detail.append(summary(rows, seq, mode))
            allrows.extend(rows)
        six = [x for x in allrows if x["seq"] in SIX]
        for label, items in (("six", six), ("all", allrows)):
            detail.append(summary(items, label, mode))
            checks.extend(
                {"scope": label, "mode": mode, "cause": a, "reason": b, "count": n}
                for (a, b), n in Counter(
                    (r["cause"], r["check"]) for r in items
                ).most_common()
            )
            for cause in ("a", "b", "c", "d", "e", "unknown", "lock"):
                part = [x for x in items if x["cause"] == cause]
                if not part:
                    continue
                bycause.append(
                    {
                        "scope": label,
                        "mode": mode,
                        "cause": cause,
                        "n": len(part),
                        "correct": sum(r["correct"] for r in part),
                        **{
                            k: finite_median(numbers(part, k))
                            for k in (
                                "covered",
                                "observed",
                                "speed",
                                "turn",
                                "lap",
                                "corners",
                                "pairs",
                                "support",
                            )
                        },
                    }
                )
    build.dump(folder / "losses.csv", detail)
    build.dump(folder / "checks.csv", checks)
    build.dump(folder / "causes.csv", bycause)


def stats(rows, label):
    n = len(rows)
    dist = numbers(rows, "speed") * numbers(rows, "dt")
    turn = numbers(rows, "turn") * numbers(rows, "dt")
    pairs = numbers(rows, "pairs")
    matches = numbers(rows, "matches")
    result = {
        "name": label,
        "frames": n,
        **{
            k: np.median(numbers(rows, k))
            for k in ["features", "matches", "contrast", "mean", "noise", "lap", "flat"]
        },
        "speed_max": np.nanmax(numbers(rows, "speed")),
        "turn_max": np.nanmax(numbers(rows, "turn")),
    }
    for name, mask in [
        ("all", np.ones(n, bool)),
        ("turn0", turn < 2),
        ("turn2_5", (turn >= 2) & (turn < 5)),
        ("turn5", turn >= 5),
        ("step0", dist < 0.03),
        ("step3_8", (dist >= 0.03) & (dist < 0.08)),
        ("step8", dist >= 0.08),
    ]:
        result[name + "_n"] = int(sum(mask & (pairs > 0)))
        result[name + "_survive"] = (
            100 * matches[mask].sum() / pairs[mask].sum()
            if pairs[mask].sum()
            else np.nan
        )
    return result


def optics():
    rows = []
    sim = []
    real = []
    for label in [*SCENES, *fetch.SIZES]:
        group = read(OUT, label + "-images")
        rows.append(stats(group, label))
        if label in SCENES:
            sim.extend(group)
        elif label in SIX:
            real.extend(group)
    rows.extend([stats(sim, "sim"), stats(real, "six")])
    build.dump(OUT / "appearance.csv", rows)


if __name__ == "__main__":
    optics()
    for i in range(1, len(sys.argv), 2):
        pictures(
            build.OUT / ("-".join(compose.resolve(x)[:9] for x in sys.argv[i : i + 2]))
        )
