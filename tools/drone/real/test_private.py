"""Only invented inputs. No capture discovery."""

import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path

if not sys.flags.isolated:
    raise SystemExit("use -I")
sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np
from scipy.spatial.transform import Rotation

import capture as c
import synthetic


class Cases(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.rows = []
        for i in range(4):
            a = np.eye(4)
            a[:3, :3] = Rotation.from_euler("z", -90, degrees=True).as_matrix()
            a[:3, 3] = [i, 2, 3]
            self.rows.append(
                {
                    "index": i,
                    "timestamp": i / 15,
                    "transform": a.ravel().tolist(),
                    "intrinsics": [555, 0, 481, 0, 530, 257, 0, 0, 1],
                    "trackingState": "normal",
                    "imageWidth": 960,
                    "imageHeight": 540,
                }
            )

    def write(self):
        (self.root / "frames.jsonl").write_text(
            "".join(json.dumps(r) + "\n" for r in self.rows)
        )
        return c.records(self.root)

    def test_axes(self):
        _, k, p, q, _ = self.write()
        np.testing.assert_equal(p[1], [1, 2, 3])
        self.assertEqual(c.upright(q[0]), 1)
        self.assertAlmostEqual(
            (q[0] * Rotation.from_euler("z", 90, degrees=True)).magnitude(), 0
        )
        crop = c.Crop(k, 960, 540, 1)
        np.testing.assert_allclose(
            crop.k,
            [
                530 * 8 / 9,
                555 * 8 / 9,
                282.5 * 8 / 9,
                481.5 * 8 / 9 - (960 * 8 / 9 - 270) / 2,
            ],
        )
        sensor = np.zeros((540, 960), "u1")
        sensor[256:259, 480:483] = 255
        view = crop.apply(sensor, 0)
        self.assertEqual(view.shape, (270, 480))
        y, x = np.where(view > 100)
        np.testing.assert_allclose(
            [x.mean() + 0.5, y.mean() + 0.5], crop.k[2:], atol=0.51
        )
        self.rows[0]["transform"] = (
            np.array(self.rows[0]["transform"]).reshape(4, 4).T.ravel().tolist()
        )
        with self.assertRaises(ValueError):
            self.write()

    def test_time(self):
        self.rows[1]["trackingState"] = "limited:excessiveMotion"
        del self.rows[2]["trackingState"]
        _, _, p, q, v = self.write()
        times = np.arange(4) / 15
        np.testing.assert_equal(
            c.trajectory(times, p, q, v, np.array([0, 0.02, 0.1, 0.2]))[2],
            [True, False, False, True],
        )
        self.rows[-1]["timestamp"] = 0.1
        with self.assertRaises(ValueError):
            self.write()

    def test_depth(self):
        z = np.full((144, 256), 1.125, "f")
        z[:, 100:] = 2
        mask = np.full(z.shape, 2, "u1")
        mask[50, 30] = 1
        r = self.rows[0]
        r["depth"] = {
            "width": 256,
            "height": 144,
            "file": "depth_00000000.f32z",
            "confidence": "depth_00000000.u8z",
        }
        a, b = [self.root / r["depth"][x] for x in ("file", "confidence")]
        a.write_bytes(synthetic.pack(z))
        b.write_bytes(synthetic.pack(mask, True))
        clean = c.screened(c.depth(self.root, r))
        self.assertEqual(clean[50, 29], 0)
        self.assertEqual(clean[50, 99], 0)
        self.assertEqual(clean[50, 31 + 4], 1.125)
        a.write_bytes(a.read_bytes()[:-1])
        with self.assertRaises(ValueError):
            c.depth(self.root, r)
        r["depth"]["file"] = "session.f16"
        with self.assertRaises(ValueError):
            c.depth(self.root, r)
        r["depth"]["file"] = "depth_00000000.f16"
        f = self.root / r["depth"]["file"]
        f.write_bytes(z.astype("<f2").tobytes())
        self.assertEqual(c.depth(self.root, r)[0, 0], 1.125)
        f.unlink()
        f.symlink_to(a)
        with self.assertRaises(OSError):
            c.depth(self.root, r)

    def test_colmap(self):
        (self.root / "scale.txt").write_text("2")
        text = self.root / "images.txt"
        text.write_text(
            "".join(f"{i + 1} 1 0 0 0 {i} 0 0 1 frame_{i:08}.png\n\n" for i in range(2))
        )
        expected = c.refined(self.root, 3)
        text.unlink()
        (self.root / "images.bin").write_bytes(
            struct.pack("<Q", 2)
            + b"".join(
                struct.pack("<I7dI", i + 1, 1, 0, 0, 0, i, 0, 0, 1)
                + f"frame_{i:08}.png".encode()
                + bytes(9)
                for i in range(2)
            )
        )
        for p, q, v in (expected, c.refined(self.root, 3)):
            np.testing.assert_equal(v, [1, 1, 0])
            np.testing.assert_allclose(p[1], [-2, 0, 0])
            np.testing.assert_allclose(q[0].apply([0, 0, -1]), [0, 0, 1], atol=1e-15)


if __name__ == "__main__":
    c.cv2.setNumThreads(1)
    unittest.main()
