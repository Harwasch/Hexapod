"""Small geometry and evidence tests, no camera build or recordings."""

import itertools
import sys
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np
from scipy.spatial.transform import Rotation

from door_record import HAZARDS, path, scenes
from door_score import EMPTY, Trial, Votes, check_script, proof, select
from door_space import REAL, half, plan, span


class TestDoors(unittest.TestCase):
    def test_split_and_simple_path(self):
        choose, report = (list(scenes(phase)) for phase in ("choose", "report"))
        self.assertEqual(len(choose), 32)
        self.assertEqual(len(report), 32 + 2 + 3 * len(HAZARDS))
        self.assertTrue({s[0] for s in choose}.isdisjoint(s[0] for s in report))
        for width, angle in itertools.product((70, 80, 90, 100), (0, 20)):
            self.assertTrue(check_script(width, angle))
            door = plan(width, angle)
            self.assertFalse((door.mask & (door.simple | door.solid)).any())
            self.assertFalse(door.path(span(half(0)), EMPTY))
            p, q, _ = path(angle)
            np.testing.assert_allclose(q[0].apply([0, 0, -1]), door.normal, atol=1e-12)
            self.assertFalse(door.allows(p[0] + 1.60 * door.normal, half(REAL)))

    def test_selection_rejects_report_and_noop(self):
        rules = Trial(plan(80, 0), "empty", 0).results()
        row = {
            "seed": 17,
            "kind": "empty",
            "honest": True,
            "clean": False,
            "still": rules,
        }
        self.assertIsNone(select([row] * 128, "still"))
        rules["rules"]["pair"]["reported"] = 0.28
        self.assertEqual(select([row] * 128, "still"), "pair")
        rules["rules"]["pair"]["touch"] = 1
        self.assertIsNone(select([row] * 128, "still"))
        with self.assertRaises(ValueError):
            select([dict(row, seed=53)] * 128, "still")

    def test_incidence(self):
        self.assertEqual(len(list(scenes("angle"))), 16)
        for width in (70, 80, 90, 100):
            self.assertTrue(check_script(width, 20, True))
        for scan in (True, False):
            _, _, frontal = path(20, scan)
            _, _, angled = path(20, scan, True)
            self.assertFalse(np.allclose(frontal, angled))
        self.assertAlmostEqual(np.degrees(np.arcsin(angled[0, -1])), 20, places=4)

    def test_geometry_can_reopen(self):
        door = plan(80, 0)
        physical = half(REAL, 0.03, 0.01, 0, 0)
        self.assertGreater(physical[0] * 2, 0.80)
        self.assertEqual(span(physical), (6, 4, 6))
        self.assertFalse(door.path(span(physical), door.all))
        box = span(half(0))
        self.assertEqual(box, (5, 3, 5))
        self.assertTrue(door.path(box, door.all))
        self.assertEqual(door.bottleneck(box, EMPTY), 24)
        self.assertEqual(door.bottleneck(box, door.all), 0)
        veto = frozenset(door.hits(door.points))
        self.assertFalse(door.path(box, door.all, veto))
        self.assertTrue(door.touches(box, door.all) & door.hazard("glass"))

    def test_every_plant_intersects_passage(self):
        door = plan(80, 0)
        for kind in HAZARDS:
            self.assertTrue(
                door.occupied(kind, door.centers[door.simple | door.mask]).any(), kind
            )
        self.assertEqual(door.hazard("glass"), door.hazard("behind"))
        self.assertTrue(door.hazard("s3"))
        self.assertTrue(door.hazard("edge"))
        self.assertFalse(door.hazard("empty"))

    def test_shift_hits_opposite_jamb(self):
        door = plan(80, 0)
        for sign in (-1, 1):
            trial = Trial(door, "empty", 0, 0.05 * sign)
            self.assertTrue(trial.hazard)
            self.assertTrue(all(door.points[k, 0] * sign < 0 for k in trial.hazard))

    def test_robust_ray(self):
        def through(depth=2.0, err=0.1, pos=0.03, turn=0.01):
            return proof(
                np.array([[0.0, 0.0, -1], [0.06, 0.0, -1], [0.0, 0.0, 1]]),
                np.array([[0.0, 0.0, -1]]),
                np.array([depth]),
                np.array([err]),
                pos,
                turn,
                Counter(),
            )

        self.assertEqual(through(), {0})
        self.assertFalse(through(depth=1.37))
        self.assertFalse(through(pos=0.09))
        self.assertFalse(through(turn=0.06))
        self.assertFalse(through(turn=np.inf))
        self.assertFalse(through(err=0.25))

    def test_separation_is_worst_case(self):
        v = Votes(1)
        v.add([0, 0], 0, 0.03)
        self.assertEqual(v.total[0], 1)
        v.add([0], 0.15, 0.03)
        self.assertFalse(v.accepted("pair", EMPTY))
        v.add([0], 0.19, 0.03)
        self.assertTrue(v.accepted("pair", EMPTY))
        self.assertFalse(v.accepted("triple", EMPTY))
        v.add([0], 0.28, 0.03)
        self.assertTrue(v.accepted("triple", EMPTY))
        self.assertFalse(v.accepted("one", {0}))

    def test_count_temporary_wrong_cells_and_veto(self):
        d = plan(80, 0)
        t = Trial(d, "glass", 0)
        row = np.zeros(17)
        row[9] = 0.05
        row[11] = 1.0
        p = path(0)[0][0]
        q = Rotation.identity()
        veto = d.hits(d.points)
        frame = Counter(nominal=4, range=3, best_mm=-8.0)
        t.observe(0, row, q, p, 0.03, d.all, veto, frame)
        self.assertEqual(t.results()["best_mm"], -8.0)
        self.assertEqual(t.results()["range"], 3)
        self.assertEqual(t.results()["rules"]["one"]["cells"], 0)
        t = Trial(d, "glass", 0)
        t.observe(0, row, q, p, 0.03, d.all, EMPTY)
        t.observe(0.1, row, q, p, 0.03, EMPTY, veto)
        one = t.results()["rules"]["one"]
        self.assertEqual(one["probe"], 0.08)
        self.assertGreater(one["touch"], 0)
        self.assertEqual(one["touch"] + one["other"], len(d.hazard("glass")))
        self.assertIsNone(t.results()["rules"]["pair"]["probe"])


if __name__ == "__main__":
    unittest.main()
