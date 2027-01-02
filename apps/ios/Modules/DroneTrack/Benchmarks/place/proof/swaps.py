"""One-factor scan interventions. No test-frame depth or truth enters the tracker."""

import csv
import io
import os
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import cv2
import numpy as np
import phone
import tum
from scipy.spatial.transform import Rotation

from collect import BASE, CHECK, DEV
from report import outcomes


def components(keys):
    t = np.array([np.frombuffer(key, "<f8", 8) for key in keys])
    a = 640 * 480
    images = [np.frombuffer(key, np.uint8, a, 64).reshape(480, 640) for key in keys]
    depth = np.array(
        [np.frombuffer(key, "<f4", a, 64 + a).reshape(480, 640) for key in keys]
    )
    return t, images, depth


def encode(t, images, depth):
    return [
        np.asarray(row, "<f8").tobytes()
        + image.tobytes()
        + np.asarray(z, "<f4").tobytes()
        for row, image, z in zip(t, images, depth, strict=True)
    ]


def rgb(keys, lens):
    # Only timestamp, scan RGB, measured camera pose proxy and intrinsics
    # participate in triangulation. The depth payload need not exist.
    a = 640 * 480
    t = np.array([np.frombuffer(key, "<f8", 8) for key in keys])
    images = [np.frombuffer(key, np.uint8, a, 64).reshape(480, 640) for key in keys]
    fx, fy, cx, cy = lens
    k = np.array(
        [[fx * 640, 0, cx * 640 - 0.5], [0, fy * 480, cy * 480 - 0.5], [0, 0, 1.0]]
    )
    metric = phone.metric_keys(
        images, k, t[:, 0], t[:, 1:4], Rotation.from_quat(t[:, 4:])
    )
    return [
        tum.doubles(t[i, 0], *p, *q.as_quat())
        + images[i].tobytes()
        + z.astype("<f4").tobytes()
        for i, p, q, z in metric
    ]


def variants(rec):
    full = rec.keys[False]
    mono = rgb(full, rec.intrinsics(True)[1])
    ideal, _, d = components(full)
    t, images, z = components(mono)
    yield "rgb", mono, 0.08
    scale = t.copy()
    scale[:, 1:4] = t[-1, 1:4] + (t[:, 1:4] - t[-1, 1:4]) / 1.02
    yield "scale", encode(scale, images, z / 1.02), 0.08
    yield "sigma", mono, 0.02
    # Use identical pixel masks before the tracker's own edge rejection.
    common = (d > 0.2) & (z > 0.2) & (d < 15) & (z < 15)
    sparse = np.where(common, d, 0)
    yield "common", encode(t, images, np.where(common, z, 0)), 0.08
    yield "depth", encode(t, images, sparse), 0.08
    yield "dense", encode(t, images, d), 0.08
    yield "depth02", encode(t, images, sparse), 0.02
    yield "dense02", encode(t, images, d), 0.02
    yield "poses", encode(ideal, images, d), 0.08
    yield "rgbd", full, 0.02


def replay(root, rec, keys, sigma):
    stream = io.BytesIO()
    rec.keys[True] = keys
    rec.send(stream, True, True, "helpers")
    stream.seek(5 * 8)
    stream.write(tum.doubles(sigma))
    exe = root / "trace/program/.build/release/Replay"
    proc = subprocess.run(
        [exe],
        input=stream.getvalue(),
        capture_output=True,
        env={**os.environ, "PLACE_CAP": "1", "PLACE_EVERY": "1"},
        check=True,
    )
    result = proc.stdout.decode().splitlines()
    n = len(rec.sample)
    assert result[-1] == f"end {n}"
    p = np.full((n, 9), np.nan)
    for line in result[:-1]:
        if line == "refused":
            continue
        tag, i, limit, *pose, turn = line.split()
        assert tag == "p"
        p[int(i)] = [*pose, limit, turn]
    events = {}
    for line in proc.stderr.decode().splitlines():
        if line.startswith("probe "):
            _, tag, *v = line.split()
            events.setdefault(tag, []).append(list(map(float, v)))
    pts = [int(v[0]) for v in events["key"]]
    fit = events.get("fit", [])
    quality = events.get("quality", [])
    return p, {
        "refused": int("refused" in result),
        "views": sum(x >= 12 for x in pts),
        "lifted": sum(x for x in pts if x >= 12),
        "supported": sum(row[1] > 0 for row in fit),
        "confident": sum(row[3] > 0.5 for row in quality),
        "held": sum(int(row[0]) for row in events.get("hold", [])),
    }


def trial(args, rec=None):
    root, name = args
    cv2.setNumThreads(1)
    if rec is None:
        rec = tum.Recording(name, controls=True)
    pos, rot, ok = [v[rec.sample] for v in rec.pose]
    truth = np.c_[pos, rot.as_quat()]
    with (BASE / f"{name}-joint.csv").open() as f:
        cover = np.array([float(row["covered"]) >= 0.20 for row in csv.DictReader(f)])
    rows = []
    for label, keys, sig in variants(rec):
        p, trace = replay(root, rec, keys, sig)
        out = outcomes(p, truth, ok, p[:, 7], p[:, 7], p[:, 8])
        for i in np.flatnonzero(out[2]):
            with (root / f"miss-{name}.csv").open("a") as f:
                csv.writer(f).writerow(
                    [
                        name,
                        label,
                        i,
                        out[5][i],
                        p[i, 7],
                        out[6][i],
                        p[i, 8],
                        int(out[5][i] > p[i, 7]),
                    ]
                )
        for scope, mask in (("all", np.ones(len(ok), bool)), ("covered", cover)):
            row = {
                "seq": name,
                "swap": label,
                "scope": scope,
                **{
                    k: int((a & mask).sum())
                    for k, a in zip(
                        ["right", "silent", "wrong", "unknown", "over"],
                        out[:5],
                        strict=True,
                    )
                },
                "overM": int(((out[5] > p[:, 7]) & ok & mask).sum()),
                **(trace if scope == "all" else {}),
            }
            rows.append(row)
        print(name, label, *list(rows[-2].values())[3:], flush=True)
    return rows


if __name__ == "__main__":
    root = Path(sys.argv[1])
    phase = sys.argv[2]
    names = DEV if phase == "dev" else CHECK
    with ProcessPoolExecutor(4) as pool:
        rows = [
            row
            for batch in pool.map(trial, [(root, name) for name in names])
            for row in batch
        ]
    with (root / f"swaps-{phase}.csv").open("x") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
