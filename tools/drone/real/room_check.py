"""Generated wall and panels. No input files, reconstruction, or private statistics required."""

import argparse
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

if not sys.flags.isolated:
    raise SystemExit("use -I")
sys.path.insert(0, str(Path(__file__).resolve().parent))

import cv2
import numpy as np
from scipy.spatial.transform import Rotation

import capture
import compose
import private_gate
import private_reference


def wall(seed, marks, contrast, light, spread):
    rng = np.random.default_rng(seed)
    base = np.full((800, 1200), light, "u1")
    for _ in range(marks):
        x, y = (
            np.array([600, 400]) + rng.uniform(-1, 1, 2) * [440 * spread, 225 * spread]
        ).astype(int)
        size = int(rng.integers(5, 18))
        for _ in range(3):
            shift = rng.integers(-size, size + 1, 2)
            shade = int(
                np.clip(
                    light + rng.choice([-1, 1]) * rng.uniform(0.5, 1) * contrast, 0, 255
                )
            )
            cv2.circle(
                base,
                (x + shift[0], y + shift[1]),
                int(rng.integers(3, size)),
                shade,
                -1,
                cv2.LINE_AA,
            )
    return base


class Invented:
    """Equivalent to the decoded phone crop. Render rays in a static metric scene."""

    def __init__(
        self,
        marks=48,
        light=126,
        contrast=85,
        spread=1.0,
        roll=16.0,
        yaw=6.0,
        gap_cm=24.0,
        blur=1.1,
        seed=812,
    ):
        self.t = 1 + np.arange(99) / 15
        self.rows = [{"depth": True} for _ in self.t]
        lens = np.array([0.9, 1.6, 0.5, 0.5])
        fov = capture.fov(lens, 1, 1)
        self.crop = SimpleNamespace(
            lens=lens, before=fov, after=fov, lost=np.zeros(2), turn=0
        )
        # Smooth transition between scan and revisit. No points or descriptors
        # are shared between the renderer and either pose estimator.
        t = self.t - 1
        a = np.clip((t - 1.55) / 1.4, 0, 1)
        a = a * a * (3 - 2 * a)
        p = np.c_[0.14 * np.sin(t * 2.65), 0.04 * np.sin(1.2 * t), -gap_cm * 0.01 * a]
        q = Rotation.from_euler(
            "YZ", np.c_[yaw * a + np.sin(2 * t) * 2, roll * a], degrees=True
        )
        self.ar = (p, q, np.ones(len(t), bool))
        self.ref = self.ar
        self.frames = []
        self.depths = []
        tex = wall(seed, marks, contrast, light, spread)
        for i in range(len(t)):
            for depth in (False, True):
                w, h = (144, 81) if depth else (480, 270)
                y, x = np.indices((h, w), dtype="f")
                u, v = ((x + 0.5) / w - 0.5) / lens[0], (0.5 - (y + 0.5) / h) / lens[1]
                m = q[i].as_matrix()
                dx, dy, dz = [r[0] * u + r[1] * v - r[2] for r in m]
                z = (-3.2 - p[i, 2]) / dz
                for left, right, front in ((-0.94, -0.38, 2.15), (0.24, 0.64, 1.68)):
                    lam = (-front - p[i, 2]) / dz
                    xx = p[i, 0] + lam * dx
                    z = np.where(
                        (left < xx) & (xx < right) & (abs(p[i, 1] + lam * dy) < 0.38),
                        lam,
                        z,
                    )
                if depth:
                    self.depths.append(z.astype("f"))
                else:
                    image = cv2.remap(
                        tex,
                        (600 + 280 * (p[i, 0] + z * dx)).astype("f"),
                        (400 - 280 * (p[i, 1] + z * dy)).astype("f"),
                        cv2.INTER_LINEAR,
                        borderMode=cv2.BORDER_REPLICATE,
                    )
                    self.frames.append(
                        cv2.GaussianBlur(image, (0, 0), blur) if blur > 0 else image
                    )

    def range_image(self, i):
        return self.depths[i]


def options(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--tracker", default=private_gate.DEFAULT_TRACKER)
    parser.add_argument("--marks", type=int, default=7)
    parser.add_argument("--light", type=int, default=126)
    parser.add_argument("--contrast", type=float, default=85)
    parser.add_argument("--spread", type=float, default=1)
    parser.add_argument("--roll", type=float, default=18)
    parser.add_argument("--yaw", type=float, default=9)
    parser.add_argument("--gap-cm", type=float, default=24)
    parser.add_argument("--blur", type=float, default=1.1)
    parser.add_argument("--seed", type=int, default=812)
    return parser.parse_args(argv)


def run(exe, root, params):
    source = Invented(**params)
    work = private_gate.workspace(root / "room")
    result = private_gate.replay(source, exe, work)
    if not private_gate.numeric(result):
        raise AssertionError("numeric outputs only")
    for split in ("prefix", "blocks"):
        data = result[split]["depth_helpers"]
        print(
            json.dumps(
                [
                    split,
                    {
                        k: data[k]
                        for k in (
                            "frames",
                            "locks",
                            "covered",
                            "checks",
                            "position_sources",
                            "offline_subset",
                        )
                    },
                ],
                allow_nan=False,
            ),
            flush=True,
        )
    return result


if __name__ == "__main__":
    cv2.setNumThreads(1)
    args = vars(options())
    tracker = private_gate.tracker_commit(args.pop("tracker"))
    with tempfile.TemporaryDirectory(dir=private_reference.MOUNT) as tmp:
        root = Path(tmp)
        compose.CACHE = root / "build"
        exe = compose.build(tracker, compose.resolve("b0046a143"))
        run(exe, root, args)
