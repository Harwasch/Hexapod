import unittest

from evidence import chances, dips, first_hit, floor_limit, rotate, through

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
