"""Checks for the quality bench's own maths (numpy + PIL; no torch, no data).

<python with numpy and PIL> -m unittest tools/bench/test_quality.py
"""

import json
import struct
import subprocess
import sys
import tempfile
import unittest
from io import BytesIO
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).parent))
import photo_quality as pq  # noqa: E402

K = (0.8, 1.42, 0.5, 0.5)


def t2kf(directory: Path, name: str, grid_mm: np.ndarray, rgb: np.ndarray) -> str:
    gh, gw = grid_mm.shape
    jpeg = BytesIO()
    Image.fromarray(rgb).save(jpeg, "JPEG", quality=95)
    data = struct.pack("<4sHH4f", b"T2KF", gw, gh, *K) + grid_mm.astype("<u2").tobytes()
    (directory / name).write_bytes(data + jpeg.getvalue())
    return name


def view(
    directory: Path, name: str, grid_mm: np.ndarray, rgb: np.ndarray, centre=(0, 0, 0)
) -> pq.View:
    file = t2kf(directory, name, grid_mm, rgb)
    return pq.View({"index": 0, "pose": [*centre, 0, 0, 0, 1], "file": file}, directory)


def smooth_image(w: int, h: int) -> np.ndarray:
    y, x = np.mgrid[0:h, 0:w]
    return np.stack(
        (128 + 100 * np.sin(x / 9), 128 + 100 * np.cos(y / 7), 128 + 60 * np.sin((x + y) / 13)), -1
    ).astype(np.uint8)


class RenderTest(unittest.TestCase):
    def test_a_flat_patch_seen_from_its_own_camera_is_its_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            rgb = smooth_image(320, 180)
            v = view(Path(tmp), "a.t2kf", np.full((45, 80), 2000), rgb)
            images, mask = pq.render(v, {"x": [v]}, 160, 90)
            truth = np.asarray(Image.fromarray(rgb).resize((160, 90), Image.Resampling.BOX), float)
            # The mesh spans grid cell centres only: a half-cell border is uncovered.
            self.assertGreater(mask.mean(), 0.95)
            self.assertGreater(pq.psnr(images["x"], truth, mask), 30)

    def test_a_dropped_face_leaves_a_hole_and_the_nearer_surface_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            far = np.full((45, 80), 3000)
            far[:, :40] = 0  # left half has no depth
            near = np.full((45, 80), 1500)
            near[:, 40:] = 0
            red = np.zeros((180, 320, 3), np.uint8)
            red[..., 0] = 255
            blue = np.zeros_like(red)
            blue[..., 2] = 255
            a = view(Path(tmp), "far.t2kf", far, red)
            b = view(Path(tmp), "near.t2kf", near, blue)
            images, mask = pq.render(a, {"x": [a, b]}, 160, 90)
            self.assertTrue(mask[5:85, 10].all() and mask[5:85, 150].all())
            self.assertGreater(images["x"][45, 10, 2], 200)  # left: only the near patch
            self.assertGreater(images["x"][45, 150, 0], 200)  # right: only the far patch

    def test_neighbours_skip_cameras_facing_away(self):
        with tempfile.TemporaryDirectory() as tmp:
            rgb = smooth_image(32, 18)
            grid = np.full((9, 16), 2000)
            target = view(Path(tmp), "t.t2kf", grid, rgb)
            close = view(Path(tmp), "c.t2kf", grid, rgb, centre=(0.1, 0, 0))
            behind = pq.View(
                {"index": 1, "pose": [0, 0, 0, 0, 1, 0, 0], "file": "c.t2kf"}, Path(tmp)
            )
            self.assertEqual(pq.neighbours(target, [0, 1], [close, behind], 8), [0])


class MergeTest(unittest.TestCase):
    def test_merge_keeps_core_keys_and_reports_missing_steps(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "baseline.json"
            target.write_text(json.dumps({"label": "baseline", "web": {"x": 1}, "upload": None}))
            run = Path(tmp) / "run"
            (run / "upload").mkdir(parents=True)
            (run / "upload" / "upload.json").write_text(json.dumps({"throughputMBps": 5}))
            subprocess.run(
                [
                    sys.executable,
                    str(Path(__file__).parent / "merge_quality.py"),
                    str(run),
                    str(target),
                ],
                check=True,
                capture_output=True,
            )
            merged = json.loads(target.read_text())
            self.assertEqual(merged["web"], {"x": 1})
            self.assertEqual(merged["upload"], {"throughputMBps": 5})
            self.assertIsNone(merged["photoQuality"]["value"])
            self.assertIsNone(merged["reconstruction"]["high"]["value"])


if __name__ == "__main__":
    unittest.main()
