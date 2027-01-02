"""One optical pass per recording. Save only numbers, never decoded images."""

import csv
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import attacks
import cv2
import evidence
import numpy as np

DEV = ("1_xyz", "1_rpy", "1_desk")
CHECK = (
    "1_room",
    "1_floor",
    "1_desk2",
    "2_large_with_loop",
    "3_nostructure_notexture_far",
)
BASE = Path.home() / ".cache/drone-scan/out/real/e24edbfc2-b0046a143"


def recorded(name):
    import tum

    assert name in DEV + CHECK
    rec = tum.Recording(name, controls=True)
    with (BASE / f"{name}-joint.csv").open() as f:
        rows = list(csv.DictReader(f))
    t = rec.times[rec.sample]
    assert np.allclose(t, [float(row["t"]) for row in rows], rtol=0, atol=1e-6)
    cover = np.array([float(row["covered"]) >= 0.2 for row in rows])
    p, q, ok = [item[rec.sample] for item in rec.pose]
    return (
        rec.keys[False],
        rec.feed,
        rec.intrinsics(True),
        {
            "t": t,
            "cover": cover,
            "ok": ok,
            "packet": rec.helpers[rec.sample],
            "truth": np.c_[p, q.as_quat()],
            "scene": name,
        },
    )


def collect(task):
    name, root = task
    cv2.setNumThreads(1)
    dest = root / f"{name}.npz"
    if dest.exists():
        raise FileExistsError(dest)
    sim = isinstance(name, int)
    keys, images, k, data = attacks.flight(name) if sim else recorded(name)
    if not sim:
        data["full"] = evidence.proposals(root / "proposal", keys, images, k, True)
    data["split"] = p = evidence.proposals(root / "proposal", keys, images, k)
    select = np.ones(len(images), bool) if sim else np.isfinite(p[:, 0])
    w = np.full((len(images), 12), np.nan)
    if select.any():
        w[select] = evidence.measure(keys, images[select], k)
    data["witness"] = w
    with dest.open("xb") as f:
        np.savez(f, **data)
    return (
        name,
        len(p),
        int(np.isfinite(p[:, 0]).sum()),
        int(np.isfinite(w[:, 0]).sum()),
    )


if __name__ == "__main__":
    root = Path(sys.argv[1])
    group = sys.argv[2]
    names = (
        DEV
        if group == "dev"
        else CHECK
        if group == "check"
        else range(int(group), int(sys.argv[3]))
    )
    with ProcessPoolExecutor(4) as pool:
        for result in pool.map(collect, ((name, root) for name in names)):
            print(*result, flush=True)
