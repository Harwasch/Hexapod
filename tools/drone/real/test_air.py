"""Unit checks for frozen thresholds and synthetic placements."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np

import air
import air_report
import passages
import score


class Tests(unittest.TestCase):
    def test_ray(self):
        ray = np.array([[0.0, 0.0, x] for x in [2.0, 2.0, 1.14, 1.17]])
        center = np.array([[x, 0.0, 1.0] for x in [0.0, 0.032, 0.0, 0.0]])
        self.assertEqual(
            air.qualify(center, ray, 0.02)[0].tolist(), [True, False, False, True]
        )
        self.assertFalse(air.qualify(center, ray, 0.08)[0][-1])

    def test_support(self):
        z = np.ones((5, 5), "f")
        z[1, 1] = 2
        self.assertFalse(air.stable(z)[2, 2])
        self.assertTrue(air.stable(z)[3, 3])
        x = [0, 0, 1]
        y = [1, 0, 1]
        self.assertIsNone(air.spread([(x, (1, 2)), (y, (1, 2))])[1])
        self.assertAlmostEqual(air.spread([(x, (0, 2)), (y, (1, 2))])[1], 45)

    def test_near(self):
        free = {(1, 1, 1), (2, 1, 1)}
        near = air.adjacent(free, {(0, 0, 0)})
        self.assertEqual(near, {(1, 1, 1)})
        for mono in (True, False):
            policy = {
                n: v
                for n, v, _, _ in air.policies(free, near, mono, {(1, 1, 1): (2, 14.9)})
            }
            self.assertEqual(policy["simple"], free - near)
            self.assertEqual(policy["two_5"], near if mono else free)
            self.assertEqual(policy["two_15"], set() if mono else free - near)

    def test_surfaces_and_rates(self):
        ids = score.cell_id([(0, 0, 0), (-1, -1, -1), (1, 1, 1), (3, 1, 1)])
        lab, n = air.components(ids)
        self.assertEqual(n, 2)
        self.assertEqual(lab[ids[1]], lab[ids[2]])
        self.assertAlmostEqual(air_report.upper(0, 100), 100 * (1 - 0.05**0.01), 5)
        self.assertIsNone(air_report.upper(0, 0))

    def test_passage(self):
        for length in (1, 8):
            narrow = passages.room(80, length, False)
            self.assertEqual(
                (narrow["current"], narrow["simple"], narrow["three_15"]), (1, 0, 1)
            )
            self.assertEqual(passages.room(100, length, False)["simple"], 1)
            self.assertEqual(passages.room(80, length, True)["four_45"], 0)

    def test_selection(self):
        def row(failed, gap, hull, free):
            return {
                "failed": failed,
                "gap": gap,
                "prefix": {"hull": hull, "free": free},
                "blocks": {"hull": 0, "free": 0},
            }

        rows = {
            "two_5": row(1, 5, 100, 500),
            "two_15": row(0, 1.99, 70, 90),
            "three_15": row(0, 2, 50, 80),
            "three_30": row(0, None, 50, 70),
            "four_45": row(0, None, 0, 0),
        }
        self.assertEqual(air_report.choose(rows), "three_15")
        rows["three_15"]["failed"] = rows["three_30"]["failed"] = 1
        self.assertEqual(air_report.choose(rows), "simple")

    def test_votes(self):
        trace = {"targets": set(), "all_votes": True}
        score.parse([b"b 0 0 0", b"c 0 0 0 1 1 2 7", b"end 0"], [], 0, trace)
        self.assertIn(0, trace["dissent"])
        self.assertEqual(len(trace["votes"][0]), 1)


if __name__ == "__main__":
    unittest.main()
