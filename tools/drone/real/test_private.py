"""Only invented inputs. No capture discovery."""

import io
import json
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

if not sys.flags.isolated:
    raise SystemExit("use -I")
sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np
from scipy.spatial.transform import Rotation

import capture as c
import personal
import private_gate
import private_reference
import private_selection as pick
import synthetic
import tum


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

    def test_video_timing_damage_and_rotation(self):
        path = self.root / "example"
        synthetic.make(path, n=4)
        rows, k, *_ = c.records(path)
        crop = c.Crop(k, 960, 540, 1)
        mov = path / "rgb.mov"
        small, t = c.video(mov, rows, crop)
        auto, _ = c.video(mov)
        self.assertEqual(auto[0].shape, (270, 480))
        np.testing.assert_allclose(auto[0], small[0], atol=1)
        self.assertEqual(small[0].shape, (270, 480))
        np.testing.assert_allclose(t, np.arange(4) / 15, atol=0.00001)
        rows[1]["timestamp"] += 0.03
        with self.assertRaises(ValueError):
            c.video(mov, rows, crop)
        mov.write_bytes(b"PRIVATE_CANARY")
        with self.assertRaises(ValueError):
            c.video(mov, rows, crop)

    def test_planted_on_imported_sidecars(self):
        # A scorer control. Inject three bad reports into otherwise exact
        # measurements of four invented exposures, without invoking Swift.
        path = self.root / "control"
        synthetic.make(path, n=4, planted=False)
        source = personal.Input(path, None)
        r = personal.Run.__new__(personal.Run)
        personal.set_lens(r, source.crop.lens)
        r.times = source.t
        r.sample = np.arange(4)
        r.bps = 1
        r.feed = np.stack(source.frames)
        r.pose = r.arrival = source.ar
        p, q, _ = r.pose
        z, labels = zip(
            *(
                personal.surfaces(source.range_image(i), r.flight, q[i], 0.62)
                for i in range(4)
            ),
            strict=True,
        )
        grid = np.array([np.rint(personal.flatten(x) * 5000) for x in z])
        r.truth = np.stack([grid, grid])
        r.labels = np.stack([personal.flatten(x) for x in labels])
        r.witnesses = r.sample
        ref, thin, _ = personal.geometry(r)
        self.assertTrue(thin and ref[0] and ref[1] - ref[0])

        # Decode signed keys back to the survey lattice.
        def free(cell):
            x = (cell + 2**39) // 2**40
            y = (cell - x * 2**40 + 2**19) // 2**20
            return [x, y, cell - x * 2**40 - y * 2**20, 1]

        raw = np.c_[np.full(4, 0.03), p, q.as_quat()]
        j = np.where(r.labels[0] == 3)[0][0]
        depths = np.array(
            [[0, j, grid[0, j] / 5000, 0.07, 0.2, 0.1, 0.04, 0.01, 0.01, 0]]
        )
        open_cell = free(min(ref[1] - ref[0]))
        trace = {
            "r": [(t + tum.LAG, 20, 15) for t in r.times],
            "v": [("candidate",)] * 4,
        }

        def score(cells):
            out = (raw, depths, np.array(cells), False)
            return personal.measure(
                r,
                (True, False, "helpers"),
                out,
                trace,
                ref,
                thin,
                np.ones((4, 2)),
                np.zeros(4, bool),
            )[0]

        self.assertEqual(score([open_cell])["passed"], 1)
        raw[-1, 1] += 0.52
        depths[0, 2] /= 0.68
        bad = score([open_cell, free(min(thin))])
        self.assertEqual(bad["over"], 1)
        self.assertEqual(bad["position_cm"][-1], 52)
        self.assertEqual(bad["distance"]["thin"]["signed_pct"][0], 32)
        self.assertEqual(bad["thin_wrong"], 1)
        self.assertEqual(bad["wrong_pct"], 50)
        self.assertEqual(bad["passed"], 0)

    def test_refined_sensor_basis(self):
        path = self.root / "reference"
        synthetic.perfect(path)
        p, q, v = c.refined(path, 105)
        self.assertTrue(v.all())
        self.assertAlmostEqual(p[-1, 0], 0.28 * np.sin(104 / 15 * 1.7))
        np.testing.assert_allclose(p[-1, 1:], [0.62, 0], atol=1e-14)
        self.assertEqual(c.upright(q[-1]), 1)

    def test_sparse_sidecars(self):
        times = 1 + np.arange(300) / 15
        rows = [{"depth": True} if i % 3 == 0 else {} for i in range(len(times))]
        valid = np.ones(len(times), bool)
        for whole in (False, True):
            scan, test = personal.split(times, rows, valid, whole)
            self.assertTrue((scan % 3 == 0).all())
            self.assertGreaterEqual(abs(times[scan, None] - times[test]).min(), 0.25)
            self.assertEqual(times[scan[-1]] > 4, whole)

    def test_surface_types(self):
        k = np.array([0.8, 1.0, 0.5, 0.5])
        z = np.full((81, 144), 2.0, "f")
        z[:, 69:75] = 1.0
        depth, labels = personal.surfaces(z, k, Rotation.identity(), 0.6)
        self.assertEqual(labels[30, 72], 3)
        self.assertEqual(labels[30, 39], 2)
        self.assertEqual(depth[30, 69], 0)
        # A floor tilted into view. Fit is only meaningful away from edges.
        q = Rotation.from_euler("x", -35, degrees=True)
        y = (40 - np.arange(81)) / 81
        z = np.tile(
            (-0.6 / (y * q.as_matrix()[1, 1] - q.as_matrix()[1, 2]))[:, None], (1, 144)
        ).astype("f")
        _, labels = personal.surfaces(z, k, q, 0.6)
        self.assertEqual(labels[60, 50], 1)

    def test_actual_wire_and_heldout_truth(self):
        r = personal.Run.__new__(personal.Run)
        personal.set_lens(r, np.array([1.0, 1.5, 0.52, 0.48]))
        r.times = np.array([4.1, 4.2])
        r.sample = np.arange(2)
        r.feed = np.zeros((2, 270, 480), "u1")
        r.helpers = np.ones((2, 9))
        r.speed = np.ones((2, 4))
        key = personal.key(
            1.0,
            np.zeros(3),
            Rotation.identity(),
            np.zeros((480, 640), "u1"),
            np.ones((480, 640), "f"),
        )
        r.keys = {True: [key], False: [key]}

        def wire(mode, mono):
            buf = io.BytesIO()
            r.send(buf, True, mono, mode)
            return buf.getvalue()

        for mono in (True, False):
            for mode in (True, "helpers"):
                first = wire(mode, mono)
                r.pose = r.truth = r.arrival = r.labels = object()
                self.assertEqual(wire(mode, mono), first)
                self.assertEqual(
                    len(first), 14 * 8 + 64 + 640 * 480 * 5 + 2 * (80 + 480 * 270)
                )

    def test_scoring_and_privacy(self):
        n = 12
        r = personal.Run.__new__(personal.Run)
        personal.set_lens(r, np.array([1.0, 1.5, 0.52, 0.48]))
        r.times = np.arange(n) * 0.1
        r.sample = np.arange(n)
        r.feed = np.zeros((n, 270, 480), "u1")
        r.pose = r.arrival = (np.zeros((n, 3)), Rotation.identity(n), np.ones(n, bool))
        r.truth = np.full((2, n, 2304), 5000)
        r.labels = np.full((n, 2304), 3)
        r.bps = 1
        raw = np.array([[0.03, 0, 0, 0, 0, 0, 0, 1.0]] * n)
        raw[8:, 1] = 0.52
        out = (
            raw,
            np.array([[0, 2, 1.5, 0.07, 0.16, 0.1, 0.04, 0.01, 0.01, 0]]),
            np.array([[0, 0, 0, 1]]),
            False,
        )
        trace = {
            "r": [(t + tum.LAG, 20, 15) for t in r.times],
            "v": [("candidate",)] * n,
        }
        stats, losses = personal.measure(
            r,
            (True, False, "helpers"),
            out,
            trace,
            ({0}, {0}),
            {0},
            np.ones((n, 2)),
            np.zeros(n, bool),
        )
        self.assertTrue(private_gate.numeric(stats))
        json.dumps(stats, allow_nan=False)
        self.assertEqual(stats["passed"], 0)
        self.assertEqual(stats["short_count"], 2)
        self.assertEqual(stats["longest_over_count"], 4)
        self.assertEqual(stats["thin_wrong"], 1)
        self.assertEqual(stats["distance"]["thin"]["far_count"], 1)
        self.assertEqual(len(losses), sum(stats["causes"].values()))
        self.assertEqual(stats["distance"]["gap_cm_15_25"]["count"], 1)

    def test_film_gauge_only_uses_scan(self):
        t = np.arange(30) * 0.1
        images = np.zeros((30, 270, 480), "u1")
        move = 0.0

        def models(_, scan, flight):
            self.assertGreaterEqual(t[flight[0]] - t[scan[-1]], 0.25)

            def rows(ids, offset, scale):
                result = []
                for i in ids:
                    x = np.array([i * 0.1, 0.0, 0.0])
                    if i in flight:
                        x[1] += move
                    mat = np.c_[tum.FLIP.as_matrix(), offset + scale * x]
                    result.append([i, 400.0, 240.0, 135.0, *mat.ravel()])
                return np.array(result)

            return rows(scan, 0, 1), rows(np.r_[scan, flight], 17, 3)

        def wire(rec):
            buf = io.BytesIO()
            rec.send(buf, True, True, False)
            return buf.getvalue()

        with (
            patch.object(private_reference, "film_models", models),
            patch.object(tum, "codec", lambda x: (x, 0)),
        ):
            first, i, p, q, a = private_reference.film_sequence(images, t)
            self.assertEqual(len(i), len(first.feed))
            np.testing.assert_allclose(q.magnitude(), 0, atol=1e-12)
            np.testing.assert_allclose(a, 0, atol=1e-12)
            move = 1.0
            second, _, p2, _, _ = private_reference.film_sequence(images, t)
            self.assertGreater(np.linalg.norm(p2 - p), 0.1)
            self.assertEqual(wire(first), wire(second))

    def test_film_error_has_no_metric_scale(self):
        positions = np.array([[-1.0, 0, 0], [0, 0, 0], [1, 0, 0]])
        truth = Rotation.identity(3)
        raw = np.c_[
            np.ones(3),
            positions + 0.1 * np.array([1, 0, 0]),
            Rotation.from_euler("y", np.full((3, 1), 5.0), degrees=True).as_quat(),
        ]
        raw[1] = np.nan
        with (
            patch.object(c, "video", return_value=([], [])),
            patch.object(
                private_reference,
                "film_sequence",
                return_value=(None, np.arange(3), positions, truth, np.zeros(4)),
            ),
            patch.object(personal.score, "run", return_value=(raw,)),
        ):
            result = private_reference.film_result(None, None)
        self.assertEqual(result["scored"], 2)
        self.assertEqual(result["scale_unknown"], 1)
        self.assertEqual(result["passed"], 0)
        self.assertEqual(result["error_pct_radius"], [10.0] * 5)
        self.assertEqual(result["turn_deg"], [5.0] * 5)
        self.assertFalse(any(k.endswith("_cm") for k in result))

    def test_long_reference_has_no_pose_retrieval(self):
        self.assertEqual(pick.limits(8, 49), (0, 8))
        self.assertEqual(pick.limits(98, 1800), (512, 8))
        xy = np.zeros((513, 4))
        xy[-1, 2] = 5
        d = np.arange(513)[:, None]
        _, kept = pick.subset(xy, d, 512)
        self.assertEqual(kept[0, 0], 512)
        self.assertEqual(len(kept), 512)
        query = np.array([[1.0, 0.1]])
        signatures = np.array([pick.signature(x) for x in (query[:, ::-1], query)])
        self.assertEqual(pick.shortlist([0, 1], signatures, query, 1), [1])

    def test_no_leaks_and_inventory(self):
        fail = self.root / "PRIVATE_CANARY"
        for name in ("own", "film"):
            cmd = Path(__file__).resolve().with_name(name)
            job = subprocess.run(
                [cmd, fail, "--private", self.root], capture_output=True, check=False
            )
            self.assertEqual(job.returncode, 2)
            self.assertEqual(job.stderr, b"")
            self.assertEqual(json.loads(job.stdout), {"input_failed": 1})
        fail.mkdir(mode=0o700)
        (fail / "counts.csv").touch()
        (fail / "other").touch()
        self.assertEqual(
            subprocess.check_output([cmd, "--list", "--private", fail]), b"counts.csv\n"
        )
        with self.assertRaises(ValueError):
            private_gate.workspace(fail)


if __name__ == "__main__":
    c.cv2.setNumThreads(1)
    unittest.main()
