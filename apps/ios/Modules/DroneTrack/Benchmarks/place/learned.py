"""Offline side check. Only pictures go to the network-free jail."""

import subprocess
from pathlib import Path

import numpy as np

CACHE = Path.home() / ".cache/drone-scan"
MOUNT = CACHE / "jail-out" / Path.cwd().name
SCRIPT = Path(__file__).resolve().relative_to(Path.cwd())


def run(rec, mask):
    src = MOUNT / "images.bin"
    dst = MOUNT / "features.bin"

    def send(f, im):
        f.write(np.asarray(im.shape, dtype="<i4").tobytes())
        f.write(im.tobytes())

    try:
        with src.open("wb") as f:
            for key in rec.keys[False]:
                # Match the integer bin average in CTracking::Image.
                a = np.frombuffer(key, dtype="u1", count=480 * 640, offset=64).reshape(
                    480, 640
                )
                x, y = np.arange(480) * 640 // 480, np.arange(360) * 480 // 360
                total = np.add.reduceat(np.add.reduceat(a, y, axis=0), x, axis=1)
                count = np.diff(np.r_[y, 480])[:, None] * np.diff(np.r_[x, 640])
                send(f, (total // count).astype("u1"))
            for im in rec.feed[mask]:
                send(f, im)
                send(f, im[:, ::-1])
        dst.unlink(missing_ok=True)
        subprocess.run(
            [
                CACHE / "bin/jail",
                "env",
                "OPENBLAS_NUM_THREADS=1",
                "OMP_NUM_THREADS=1",
                "python3",
                "-I",
                "/repo/" + str(SCRIPT.with_name("xfeat.py")),
                src.name,
                dst.name,
            ],
            check=True,
        )
        return {
            "PLACE_FEATURES": str(dst),
            "PLACE_MASK": "".join("1" if a else "0" for a in mask),
        }
    finally:
        src.unlink(missing_ok=True)
