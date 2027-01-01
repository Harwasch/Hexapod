import io
import os
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

import cv2
import numpy as np
from scipy.spatial.transform import Rotation

import aerial
import aerial_fetch
import build
import compose
import diagnosis
import fetch
import phone
import report
import score
import tum


class RealTests(unittest.TestCase):
    def test_shared_observation_and_warning_contract(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ),
            patch.object(compose, "CACHE", Path(tmp)),
        ):
            for tracker, depth in [
                ("723170cf7", "b0046a143"),
                ("e24edbfc2", "281d25f6a"),
                ("e24edbfc2", "43a572592"),
            ]:
                src = (
                    compose.prepare(compose.resolve(tracker), compose.resolve(depth))
                    / "Sources"
                )
                self.assertIn("double lag", (src / "CTracking/Stereo.hpp").read_text())
                self.assertIn(
                    "possibleObstacles:", (src / "DroneKit/Seams.swift").read_text()
                )
                self.assertIn(
                    "dt_possible(", (src / "CTracking/include/CTracking.h").read_text()
                )
                self.assertEqual(
                    (src / "DroneTrack/StereoGrid.swift").exists(),
                    depth in ("43a572592", "281d25f6a"),
                )

    def test_members(self):
        def member(path, kind=tarfile.REGTYPE):
            m = tarfile.TarInfo(path)
            m.size = 50
            m.type = kind
            return fetch.member(m, "root")

        self.assertEqual(member("root/rgb/1.2.png"), "rgb/1.2.png")
        self.assertIsNone(member("root/rgb/1.2.py"))
        for path in [
            "/root/x",
            "root/../rgb/1.2.png",
            "root/rgb/./1.2.png",
            "other/x",
            "root/\\foo",
        ]:
            with self.assertRaises(ValueError):
                member(path)
        for typ in [tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.FIFOTYPE]:
            with self.assertRaises(ValueError):
                member("root/groundtruth.txt", typ)

    def test_flight_allowlist(self):
        self.assertEqual(
            aerial_fetch.selected(zipfile.ZipInfo("tower/video.MP4")), "video.MP4"
        )
        self.assertIsNone(aerial_fetch.selected(zipfile.ZipInfo("tower/points3D.txt")))
        for name in ["../video.MP4", "/video.MP4", "tower/../../video.MP4"]:
            with self.assertRaises(ValueError):
                aerial_fetch.selected(zipfile.ZipInfo(name))
        link = zipfile.ZipInfo("tower/cameras.txt")
        link.external_attr = 0o120777 << 16
        with self.assertRaises(ValueError):
            aerial_fetch.selected(link)

    def test_flight_basis_and_no_geometry(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(aerial, "CLIP", Path(tmp)),
        ):
            (Path(tmp) / "images_30fps.txt").write_text(
                "# COLMAP\n1 1 0 0 0 -2 4 0 0 00000030.png\n\n"
            )
            table = aerial.reference(30)
            np.testing.assert_equal(table[0], [2, 2, -4, 0, 0, 0, 0, 1])
            pose = np.array([[0.03, 0, 0, 0, 0, 0, 0, 1.0]])
            ref = (np.zeros((1, 3)), Rotation.identity(1), np.ones(1, bool))
            rec = SimpleNamespace(
                seq="JB3D_tower",
                indices=lambda _: np.array([0]),
                times=np.array([2.0]),
                pose=ref,
                arrival=ref,
                truth=None,
            )
            row = score.measure(
                rec,
                (False, False, False),
                (set(), set()),
                (pose, np.empty((0, 10)), np.empty((0, 4)), False),
            )
            summary = build.report(Path(tmp), [row])
            self.assertEqual(summary[0]["verdict"], "POSE-PASS")
            self.assertTrue(np.isnan(summary[0]["wrong"]))
            self.assertEqual(summary[1]["name"], "outdoor")
            self.assertEqual((Path(tmp) / "fit.csv").read_text(), "unavailable\n")

    def test_exclusive_reasons(self):
        locked = np.array([0, 0, 0, 0, 0, 1, 0, 0], bool)
        covered = np.array([0, 0.15, 0.4, 0.5, 0.4, 0.4, 0.4, 0.4])
        valid = covered + 0.1
        fast = np.array([0, 0, 1, 0, 0, 0, 0, 0], bool)
        weak = np.array([0, 0, 1, 1, 0, 0, 0, 0], bool)
        causes = list(
            diagnosis.causes(
                locked, covered, valid, fast, weak, ["no-supported-fit"] * 8
            )
        )
        self.assertEqual(causes, ["unknown", "a", "b", "c", "d", "lock", "d", "e"])

    def test_cover_requires_same_surface(self):
        z = np.full((480, 640), 2, dtype="<f4")
        rec = SimpleNamespace(
            seq="1_xyz",
            pose=(np.zeros((2, 3)), Rotation.identity(2), np.ones(2, bool)),
            sample=[0, 1],
            truth=np.full((2, 2, 2304), 10000),
            keys={
                False: [
                    tum.doubles(0, 0, 0, 0, 0, 0, 0, 1) + bytes(640 * 480) + z.tobytes()
                ]
            },
        )
        rec.truth[1, 1] = 5000
        np.testing.assert_allclose(diagnosis.coverage(rec), [[1, 1], [0, 1]])

    def test_empty_motion_is_missing(self):
        self.assertTrue(np.isnan(report.finite_median(np.array([np.nan]))))
        self.assertEqual(report.finite_median(np.array([np.nan, 1, 3])), 2)

    def test_stretches(self):
        mask = np.array([1, 1, 1, 0, 1, 1, 1, 1, 1, 0, 1], bool)
        np.testing.assert_equal(
            report.stretches(mask), [0, 0, 0, 0, 1, 1, 1, 1, 1, 0, 0]
        )

    def test_missing_truth_cannot_be_success(self):
        rows = [
            {
                "lock": 0,
                "cause": "unknown",
                "valid": 0,
                "helper": 0,
                "observed": 0,
                "registered": 1,
                "correct": 0,
                "metres": np.nan,
                "covered": 0,
                "paired": 0,
                "pace": 0,
            }
        ]
        result = report.summary(rows, "seq", "feed-rgbd-helpers")
        self.assertEqual(result["registered_scored"], 0)
        self.assertEqual(result["unknown"], 1)
        self.assertEqual(result["extra"], 0)

    def test_lens(self):
        a, b = tum.lens("1", False), tum.lens("1", True)
        self.assertAlmostEqual(a[1] * 480, b[1] * 360)
        self.assertAlmostEqual(a[3] * 480 - 60, b[3] * 360)
        self.assertAlmostEqual(b[2] * 640, 319.1)
        t = np.r_[np.arange(5) / 30, np.arange(9, 21) / 30]
        self.assertEqual(tum.cadence(t).tolist(), [0, 3, 5, 8, 11, 14])

    def test_camera_crop_projects_off_axis(self):
        for camera, (fx, fy, cx, cy, *_) in tum.CAMERAS.items():
            k = tum.lens(camera, True) * [480, 270, 480, 270]
            np.testing.assert_allclose(
                k[:2] * [0.1, -0.3] + k[2:] - 0.5,
                0.75 * np.array([cx + fx * 0.1 + 0.5, cy - fy * 0.3 - 60 + 0.5]) - 0.5,
            )
        self.assertFalse(any(tum.CAMERAS["3"][4:]))

    def test_split_guard(self):
        t = 1 + np.arange(900) / 30
        a, b = phone.split(t, True)
        self.assertEqual(len(np.intersect1d(a, b)), 0)
        self.assertGreaterEqual(abs(t[a, None] - t[b]).min(), 0.25)
        self.assertGreater(t[a[-1]], t[b[-1]] - 4.1)

    def test_receipt_and_scale(self):
        t = np.arange(201) / 100
        table = np.zeros((201, 8))
        table[:, 0] = t
        table[:, 1] = 0.45 * t
        table[:, 7] = 1
        at = np.array([0.63, 0.64])
        a = phone.packets(table, at, 0)
        np.testing.assert_allclose(a[:, 0], [0.54, 0.64])
        np.testing.assert_allclose(a[:, 1:5] * 10, np.round(a[:, 1:5] * 10))
        table[t > 0.61, 1] = 5
        np.testing.assert_equal(a, phone.packets(table, at, 0))
        p = np.zeros((3, 3))
        new, rot = phone.drift(np.array([0, 0.5, 1]), p, Rotation.identity(3))
        np.testing.assert_equal(new[-1], p[-1])
        self.assertGreater(np.linalg.norm(new[0]), 0)
        self.assertEqual(rot[-1].magnitude(), 0)

    def test_invalid_depth_edges(self):
        a = np.full((20, 20), 5000, dtype=np.uint16)
        a[8, 8] = 0
        a[:, 14:] = 8000
        z = tum.filter_depth(a)
        self.assertEqual(z[8, 5], 0)
        self.assertEqual(z[11, 15], 0)
        self.assertEqual(z[6, 18], 8000)
        self.assertFalse(tum.filter_depth(a * 4).any())
        self.assertFalse(tum.filter_depth(a // 3).any())

    def test_codec(self):
        x = np.random.default_rng(7).integers(0, 256, (4, 270, 480), dtype=np.uint8)
        decoded, rate = tum.codec(x)
        self.assertEqual(decoded.shape, x.shape)
        self.assertTrue(rate > 0 and (x != decoded).any())

    def test_velocity_lag(self):
        table = np.zeros((101, 8))
        table[:, 0] = np.arange(101) * 0.01
        table[:, 1] = table[:, 0] * 0.24
        table[:, 7] = 1
        packet = tum.telemetry(table, np.array([0.53, 0.54]), -0.6)
        np.testing.assert_allclose(packet[:, 0], [0.44, 0.54])
        np.testing.assert_allclose(np.linalg.norm(packet[:, 1:], axis=1), 0.2)
        table = np.delete(table, np.arange(30, 50), axis=0)
        self.assertTrue(np.isnan(tum.telemetry(table, np.array([0.53]), -0.6)[0, 1]))

    def test_truth_stays_out_of_stream(self):
        r = tum.Recording.__new__(tum.Recording)
        r.seq = "1_xyz"
        r.keys = {False: []}
        r.raw = np.ones((1, 2, 3), np.uint8)
        r.times = np.array([5.0])
        r.pitch = 0.0

        def stream():
            out = io.BytesIO()
            r.send(out, False, False, False)
            return out.getvalue()

        a = stream()
        r.truth = r.pose = r.speed = object()
        self.assertEqual(a, stream())
        self.assertEqual(len(a), 24 * 8 + 6)

    def test_over_limit_and_false_free(self):
        pose = np.array([[0.03, 0, 0, 0, 0, 0, 0, 1.0]] * 4)
        q = Rotation.identity(4)
        ref = (np.zeros((4, 3)), q, np.ones(4, bool))
        rec = SimpleNamespace(
            seq="1_xyz",
            indices=lambda _: np.arange(4),
            pose=ref,
            arrival=ref,
            times=np.arange(4) * 0.1,
            truth=np.full((2, 4, 2304), 5000),
        )
        depth = np.array([[0, 0, 1.0, 0.07, 0.15, 0.09, 0.062, 0.03, 0, 0]])
        result = (pose, depth, np.array([[0, 0, 0, 0]]), False)

        def measure():
            return score.measure(rec, (False, False, False), ({12}, {0, 12}), result)

        self.assertEqual(score.stats([measure()])["verdict"], "PASS")
        hit = score.measure(rec, (False, False, False), ({0}, {0}), result)
        self.assertEqual(score.stats([hit])["verdict"], "FAIL")
        pose[1:3, 1] = 0.06
        depth[0, 2] = 1.5
        bad = score.stats([measure()])
        self.assertEqual(bad["far"], 1)
        self.assertEqual(bad["worst"], 2)
        self.assertEqual(bad["over_pct"], 50)
        self.assertAlmostEqual(bad["longest"], 0.1)
        self.assertEqual(bad["verdict"], "FAIL")
        pose[:] = np.nan
        result = (pose, depth[:0], result[2], False)
        self.assertEqual(score.stats([measure()])["verdict"], "FAIL")

    def test_trace_and_buckets(self):
        p, d, _, _ = score.parse(
            [b"d 0 5 0.1 1.3 0.06", b"end 1"], [b"s 0.1 5 0.15 0.07 0.06 0.02 0 0"], 1
        )
        self.assertTrue(np.isnan(p).all())
        self.assertEqual(d[0, 4], 0.15)
        samples = np.ones((4, 10))
        samples[:, 2] = [0.14, 0.15, 0.25, 0.4]
        gaps = [row for row in score.split(samples) if row["axis"] == "gap"]
        self.assertEqual([r["n"] for r in gaps], [1] * 4)
        with self.assertRaises(KeyError):
            score.parse([b"d 0 5 0.1 1.3 0.06", b"end 1"], [], 1)

    def test_holdout_does_not_fit(self):
        data = np.zeros((100, 10))
        data[:, 2] = np.linspace(0.1, 0.5, 100)
        data[:, 5] = np.linspace(0.09, 0.05, 100)
        data[:, 0] = np.hypot(0.03, 0.005 / data[:, 2])
        other = data.copy()
        other[:, 0] = 1.0
        for a, b in zip(score.fit(data, data), score.fit(data, other), strict=True):
            self.assertEqual(a["floor"], b["floor"])
            self.assertEqual(b["check_pct"], 0)


if __name__ == "__main__":
    cv2.setNumThreads(1)
    unittest.main()
