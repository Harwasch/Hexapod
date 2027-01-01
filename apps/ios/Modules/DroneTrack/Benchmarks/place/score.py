"""TUM prefix, feed, full helpers. A single pass per chosen version and recording."""

import csv
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import learned
import numpy as np
import tum
from scipy.spatial.transform import Rotation

ROOT = Path.home() / ".cache/drone-scan"
BASE = ROOT / "out/real/e24edbfc2-b0046a143"
DEV = ["1_xyz", "1_rpy", "1_desk"]
CHECK = [
    "1_room",
    "1_floor",
    "1_desk2",
    "2_large_with_loop",
    "3_nostructure_notexture_far",
]


def gap(times, missing):
    # Entire silent period, ending at the next delivery. Count a final
    # missing frame as one nominal period. Do not join different recordings.
    change = np.diff(np.r_[0, missing, 0])
    edges = np.r_[times, times[-1] + 0.1]
    return np.max(
        edges[np.where(change == -1)] - edges[np.where(change == 1)], initial=0.0
    )


def classify(answers, truth):
    p, q, ok = truth
    issued = np.isfinite(answers[:, 0])
    active = issued & ok
    metres = np.full(len(ok), np.nan)
    radians = metres.copy()
    if active.any():
        metres[active] = np.linalg.norm(answers[active, 1:4] - p[active], axis=1)
        radians[active] = (
            Rotation.from_quat(answers[active, 4:8]) * q[active].inv()
        ).magnitude()
    over = metres > answers[:, 0]
    over_turn = radians > answers[:, 8]
    right = active & (metres <= 0.20) & (radians <= np.deg2rad(5)) & ~over & ~over_turn
    return {
        "right": right,
        "silent": ~issued,
        "wrong": active & ~right,
        "unknown": issued & ~ok,
        "over": over,
        "over_turn": over_turn,
        "metres": metres,
        "radians": radians,
    }


def parse(data, count):
    answers = np.full((count, 9), np.nan)
    lines = data.decode().splitlines()
    assert lines[-1] == f"end {count}"
    for line in lines[:-1]:
        if line == "refused":
            continue
        tag, i, *fields = line.split()
        i = int(i)
        assert tag == "p" and 0 <= i < count and np.isnan(answers[i, 0])
        if len(fields) == 8:
            fields.append("inf")
        answers[i] = list(map(float, fields))
        assert (
            np.all(np.isfinite(answers[i, :8]))
            and answers[i, 0] > 0
            and answers[i, 8] >= 0
        )
    return answers


def evaluate(rec, mask, baseline, results, name, out):
    ids = rec.sample
    times = rec.times[ids]
    n = len(ids)
    values = parse(results.stdout, n)

    def truth(t):
        return tuple(v[ids] for v in t)

    stats = classify(values, truth(rec.pose))
    arrived = classify(values, truth(rec.arrival))
    traces = np.zeros((n, 4))
    for row in results.stderr.decode().splitlines():
        if not row.startswith(("start ", "carry ")):
            print(row, file=sys.stderr)
            continue
        tag, t, *v = row.split()
        delta = abs(times + tum.LAG - float(t))
        i = delta.argmin()
        assert delta[i] < 1e-6
        if tag == "start":
            traces[i, 0] = 1
        else:
            traces[i, 1:] = list(map(float, v))
    with (out / f"{rec.seq}-{name}.csv").open("x") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "i",
                "time",
                "covered",
                "before",
                "limit",
                "turnLimit",
                *stats,
                "arrivalMetres",
                "arrivalRadians",
                "started",
                "age",
                "addedMetres",
                "addedRadians",
            ]
        )
        for i, t in enumerate(times):
            w.writerow(
                [
                    i,
                    t,
                    int(mask[i]),
                    int(baseline[i]),
                    values[i, 0],
                    values[i, 8],
                    *(v[i] for v in stats.values()),
                    arrived["metres"][i],
                    arrived["radians"][i],
                    *traces[i],
                ]
            )
    for scope, selected in (("covered", mask), ("all", np.ones(n, bool))):
        if scope == "all" and name == "XFeat":
            continue
        lock = selected & ~stats["silent"]
        stated = lock & np.isfinite(values[:, 8])
        row = {
            "seq": rec.seq,
            "version": name,
            "scope": scope,
            "frames": selected.sum(),
        }
        for key in ("right", "silent", "wrong", "unknown", "over", "over_turn"):
            row[key] = np.sum(selected & stats[key])
        row.update(
            arrival_over=np.sum(selected & arrived["over"]),
            lost=np.sum(selected & baseline & ~stats["right"]),
            gained=np.sum(selected & ~baseline & stats["right"]),
            gap=round(gap(times, selected & stats["silent"]), 5),
            max_bound=values[lock, 0].max(initial=0),
            unstated=(lock & ~stated).sum(),
            max_turn=values[stated, 8].max(initial=0),
            started=int(traces[selected, 0].sum()),
            carried=np.sum(lock & (traces[:, 1] > 0)),
            oldest=traces[lock, 1].max(initial=0),
        )
        summary = out / "summary.csv"
        with summary.open("a") as f:
            w = csv.DictWriter(f, fieldnames=list(row))
            if f.tell() == 0:
                w.writeheader()
            w.writerow(row)
        if scope == "covered":
            print(
                rec.seq,
                name,
                *(row[k] for k in ("right", "silent", "wrong", "lost", "carried")),
                flush=True,
            )
    if name == "before":
        assert np.array_equal(~stats["silent"], baseline), "baseline replay changed"


def run(seq, out, programs):
    rec = tum.Recording(seq, controls=True)
    with (BASE / f"{seq}-joint.csv").open() as src:
        rows = list(csv.DictReader(src))
    assert len(rows) == len(rec.sample)
    assert np.allclose(
        [float(r["t"]) for r in rows], rec.times[rec.sample], rtol=0, atol=1e-6
    )
    mask = np.array([float(r["covered"]) >= 0.20 for r in rows])
    before = np.array([int(r["lock"]) > 0 for r in rows])
    assert len(rec.keys[False]) <= 8, "score full and capped standalone separately"
    with tempfile.NamedTemporaryFile() as f:
        rec.send(f, True, False, "helpers")
        f.flush()

        def execute(item):
            version, program = item.split("=", 1)
            args = [program]
            env = os.environ.copy()
            if version == "XFeat":
                env.update(learned.run(rec, mask))
                args.append("features")
            if version.startswith(("cap", "full")):
                env["PLACE_CAP"] = str(int(version.startswith("cap")))
                env["PLACE_EVERY"] = version[-1]
            with open(f.name, "rb") as recorded:
                result = subprocess.run(
                    args, check=False, stdin=recorded, capture_output=True, env=env
                )
                if result.returncode:
                    print(result.stderr.decode(), file=sys.stderr)
                    result.check_returncode()
                return version, result

        # Share the same compressed bitstream, each process reads at its own
        # offset. A single writer checks and records results in declared order.
        with ThreadPoolExecutor(max_workers=3) as pool:
            for version, result in pool.map(execute, programs):
                evaluate(rec, mask, before, result, version, out)


if __name__ == "__main__":
    cv2.setNumThreads(1)
    _, split, dest, *programs = sys.argv
    assert programs and split in ("dev", "check", "gate")
    out = Path(dest)
    out.mkdir(exist_ok=False)
    for name in {"dev": DEV, "check": CHECK, "gate": DEV + CHECK}[split]:
        run(name, out, programs)
    (out / "complete").touch()
