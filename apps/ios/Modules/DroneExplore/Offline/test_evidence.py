import json
import unittest
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory

from evidence import chances, dips, explain, first_hit, floor_limit, rotate, through

floor = [(0, "oak", [-3, -0.15, -3], [3, 0, 3])]
desk = [(1, "oak", [-1, 0.7, -1], [1, 0.8, 1])]


class Evidence(unittest.TestCase):
    def test_nearest_surface_can_prevent_clearing(self):
        self.assertEqual(
            first_hit([0, 1.8, 0], [0, -1, 0], floor + desk), (1, 1, "oak")
        )
        self.assertGreater(through([0, 1.8, 0], [0, 0.5, 0], floor, 0.108, 0.089)[0], 0)
        self.assertLess(
            through([0, 1.8, 0], [0, 0.5, 0], floor + desk, 0.108, 0.089)[0], 0
        )
        self.assertEqual(rotate([0, 0, 0, 1], [0, 0, -1]), [0, 0, -1])

    def test_count_downcrossings_not_delivery_ticks(self):
        frames = [
            {"flight": "flying", "confidence": c, "n": i}
            for i, c in enumerate([0.75, 0.7497, 0.74, 0.69, 0.75, 0.68])
        ]
        self.assertEqual([a["n"] for a in dips(frames)], [1, 5])

    def test_only_framed_later_depth_can_offer_a_new_witness(self):
        p = [0, 1.8, 0]
        c = [0, 0.5, 0]
        q = [-(2**-0.5), 0, 0, 2**-0.5]
        views = [(0, p, q), (1, p, [0, 0, 0, 1]), (2, p, q)]
        self.assertEqual(chances(views, floor, c, 0, 0.108, 0.089), (1, 1, 2))
        self.assertEqual(chances(views, desk, c, 0, 0.108, 0.089), (1, 0, ""))

    def test_floor_bound_includes_off_centre_crossings(self):
        p = [0, 1.26, 0]
        c = [0, 0.24, -1]
        self.assertLess(floor_limit(p, c, 0.119, 0.101), 0)
        self.assertGreater(
            floor_limit(p, c, 0.119, 0.101), through(p, c, floor, 0.119, 0.101)[0]
        )
        self.assertGreater(floor_limit(p, [0, 0.4, -1], 0.119, 0.101), 0)

    def test_delivery_after_choice_does_not_make_an_older_picture_a_witness(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "after" / "real" / "homes-1"
            path.mkdir(parents=True)
            ticks = [
                {
                    "time": i * 0.05,
                    "i": i,
                    "stamp": 0.18,
                    "confidence": 0.9,
                    "flight": "flying",
                    "returning": i == 3,
                    "reason": "noWayHome" if i == 3 else "explorer",
                }
                for i in range(5)
            ]
            (path / "ticks.jsonl").write_text(
                "".join(json.dumps(a) + "\n" for a in ticks)
            )
            (
                path / "worker.log"
            ).write_text("""ROOM_IMAGE 0.18 1 0 0 0 0 0 0 1 0 0 100 false
ROOM_SCORE 0 0 0
ROOM_PATCH 0 1 0 0 0 0 1
ROOM_JOINT 0.15 0 0 -10 0 0
ROOM_FILE 1 0.5
ROOM_FILE 2 0.6
""")
            out = defaultdict(list)
            explain(path, out)
            self.assertEqual(out["looks"][0]["framed"], 0)
            self.assertEqual([v["n"] for v in out["file"]], [1])
            self.assertEqual(out["audit"][0]["returnNoWayHome"], 0.05)
