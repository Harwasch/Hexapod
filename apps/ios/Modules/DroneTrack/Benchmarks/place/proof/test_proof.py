import unittest

import numpy as np
from scipy.spatial.transform import Rotation as R

import evidence as ev
import rules


class Tests(unittest.TestCase):
    def setUp(self):
        self.t = np.arange(11) / 10
        self.p = np.zeros((11, 8))
        self.p[:, 0] = 0.5 * self.t
        self.p[:, 6] = 1
        self.p[:, 7] = 0.06
        self.w = np.c_[self.p[:, :7], np.tile([0.05, 0.03, 30, 8, 2], (11, 1))]
        self.h = np.zeros((11, 9))
        self.h[:, 0] = self.t + 0.04
        self.h[:, 1] = 0.5

    def accepted(self):
        rows = rules.evaluate(
            self.t, rules.motion(self.t, self.h), self.p, self.w, "attack"
        )
        return {
            key: np.flatnonzero(np.isfinite(span)).tolist() for key, span, _, _ in rows
        }

    def test_split(self):
        img = np.ones((1, 270, 480), np.uint8)
        self.assertTrue(
            np.all((ev.partition(img, True) == 1) ^ (ev.partition(img, False) == 1))
        )
        k = bytes(64) + bytes([1]) * (640 * 480) + np.ones(640 * 480, "<f4").tobytes()
        a, b = [ev.key_part(k, i) for i in (True, False)]
        for dtype, count, offset in [
            ("B", 640 * 480, 64),
            ("<f4", 640 * 480, 64 + 640 * 480),
        ]:
            self.assertTrue(
                np.all(
                    (np.frombuffer(a, dtype, count, offset) == 1)
                    ^ (np.frombuffer(b, dtype, count, offset) == 1)
                )
            )

    def test_moving(self):
        self.assertEqual(self.accepted()["3-1-1.5"], list(range(6, 11)))

    def test_equal_shelf(self):
        self.w[:, 10] = 30
        self.assertFalse(any(self.accepted().values()))

    def test_only_one_view(self):
        self.w[:, 11] = 1
        self.assertFalse(any(self.accepted().values()))

    def test_consistent_wrong_place(self):
        self.p[:, 0] += 0.16
        self.assertFalse(any(self.accepted().values()))
        self.assertTrue(self.graph()[-1])

    def graph(self):
        return next(rules.edges(self.t, self.p, rules.motion(self.t, self.h)))

    def test_still(self):
        self.h[:, 1] = 0
        self.assertFalse(any(self.graph()))

    def test_bad_packet(self):
        self.h[5, 1] = np.nan
        self.assertFalse(self.graph()[6])

    def test_wrong_turn(self):
        self.p[-1, 3:7] = R.from_euler("y", 0.3).as_quat()
        self.assertFalse(self.graph()[-1])

    def test_all_pairs(self):
        self.assertFalse(
            np.isfinite(
                rules.agreement(self.t[:3], [set(), {0}, {1}], np.ones(3, bool), 3)
            ).any()
        )

    def test_searches_alias(self):
        poses = list(ev.aliases(np.zeros(3), np.eye(3), []))
        self.assertTrue(any(np.allclose(p, [0.2, 0, 0]) for p, _ in poses))
        self.assertTrue(
            any(
                np.allclose(r, R.from_euler("y", 90, degrees=True).as_matrix())
                for _, r in poses
            )
        )

    def test_nonplanar_witness(self):
        # Exercise AP3P, many-to-many scoring and the Jacobian on a
        # small known cloud, including the 8-neighbour cap.
        rng = np.random.default_rng(17)
        x = rng.uniform(-1, 1, (40, 3))
        x[:, 2] -= 3
        k = ev.lens((0.8, 1.4, 0.5, 0.5), 480, 270)
        u = (x * ev.FLIP) @ k.T
        u = u[:, :2] / u[:, 2:]
        desc = rng.uniform(0, 120, (40, 128)).astype(np.float32)
        clean, allpairs = ev.matches((x, desc, None, None), u, desc)
        a, b = next(ev.hypotheses(*clean, k))
        self.assertLess(np.linalg.norm(a), 1e-4)
        self.assertGreater(ev.support(a, b, k, allpairs), 30)
        self.assertIsNotNone(ev.uncertainty(a, b, k, clean))

    def test_scoring(self):
        import report

        self.p[1, 0] += 0.16
        self.p[2, 3:7] = R.from_euler("y", 0.02).as_quat()
        issued = np.zeros(len(self.t))
        issued[3] = np.nan
        valid = np.ones(len(self.t), bool)
        valid[4] = False
        out = report.outcomes(
            self.p,
            self.w[:, :7],
            valid,
            issued,
            self.p[:, 7],
            np.full(len(valid), 0.01),
        )
        total = report.Scores()
        total.add(
            self.t,
            np.ones(len(self.t), bool),
            out,
            issued,
            self.p[:, 7],
            np.zeros(len(valid)),
            valid,
            4,
            0.16,
        )
        row = total.row()
        self.assertEqual(
            (row["right"], row["silent"], row["wrong"], row["unknown"], row["over"]),
            (7, 1, 2, 1, 2),
        )
        self.assertEqual(row["gap"], 0.4)
        self.assertEqual(row["nearStep"], 1)

    def test_sparse_sites_and_scale(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        from swaps import components, encode, variants

        t = np.array(
            [
                [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0],
                [1.0, 1.02, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0],
            ]
        )
        images = np.zeros((2, 480, 640), np.uint8)
        z = images.astype(np.float32)
        z[:, :4] = 2.04
        mono = encode(t, images, z)
        d = np.full_like(z, 2.0)
        d[:, 0] = 0
        scan = SimpleNamespace(
            keys={False: encode(t, images, d)}, intrinsics=lambda _: (None, None)
        )
        with patch("swaps.rgb", return_value=mono):
            v = {name: (keys, sigma) for name, keys, sigma in variants(scan)}
        a, _, b = components(v["scale"][0])
        self.assertAlmostEqual(a[1, 1] - a[0, 1], 1.0)
        self.assertTrue(np.allclose(b[z > 0], 2.0))
        self.assertEqual(v["sigma"][0], mono)
        self.assertTrue(
            np.array_equal(
                components(v["common"][0])[2] > 0, components(v["depth"][0])[2] > 0
            )
        )

    def test_no_skipped_picture(self):
        self.w[5, :] = np.nan
        self.assertNotIn(6, self.accepted()["3-1-1.5"])

    def test_subthreshold_tile(self):
        from report import outcomes

        self.p[0, 0] += 0.16
        n = len(self.t)
        result = outcomes(
            self.p,
            self.w[:, :7],
            np.ones(n, bool),
            np.zeros(n),
            np.ones(n),
            np.ones(n),
            0.16,
        )
        self.assertTrue(result[2][0])
        self.assertFalse(result[4][0])

    def test_scan_partition_before_flow(self):
        from unittest.mock import patch

        import collect

        key = bytes(64) + bytes([1]) * (640 * 480) + bytes(640 * 480 * 4)
        with patch("swaps.rgb", side_effect=lambda keys, lens: keys):
            _, a, b, _ = list(collect.channels([key] * 2, (None, None)))[1]
        for v, w in zip(a, b, strict=True):
            self.assertEqual(len(v), 64 + 640 * 480)
            self.assertTrue(
                np.all(
                    (np.frombuffer(v, np.uint8)[64:] == 1)
                    ^ (np.frombuffer(w, np.uint8)[64:] == 1)
                )
            )

    def test_resume_after_swaps(self):
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import patch

        import collect

        fake = SimpleNamespace(
            times=np.array([2.0]),
            sample=np.array([0]),
            pose=(np.zeros((1, 3)), R.identity(1), np.ones(1, bool)),
            feed=None,
            helpers=np.zeros((1, 9)),
            intrinsics=lambda _: None,
            keys={False: []},
        )
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "1_room-joint.csv").write_text("t,covered\n2,.4\n")
            with (
                patch.object(collect, "BASE", root),
                patch("tum.Recording", return_value=fake),
                patch("swaps.trial", return_value=[{"seq": "1_room"}] * 20) as spy,
            ):
                for _ in range(2):
                    self.assertTrue(collect.recorded("1_room", root)[3]["cover"][0])
                spy.assert_called_once()
