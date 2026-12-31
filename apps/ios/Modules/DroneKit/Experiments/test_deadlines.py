import unittest

from deadlines import price, overlaps, moving


class DeadlineTests(unittest.TestCase):
    def test_rounding_and_reversal(self):
        self.assertFalse(moving(0.18, 0.18, 2))
        self.assertFalse(moving(0, 0, 2))
        self.assertTrue(moving(-0.2, 0, 2))
        self.assertTrue(moving(0, 0.3, 2))
        self.assertFalse(moving(0.3, 0, 1.99))

    def test_arrival_and_stay(self):
        self.assertFalse(overlaps(5, 5.1, 0))
        self.assertTrue(overlaps(5, -115, 0.4))
        self.assertFalse(overlaps(5, -116, 0))
        self.assertFalse(overlaps(5, 4, 0.6))

    def test_clear_air_and_wall_are_different(self):
        rows = price(108, wind=(0, 0.12), split=True)
        self.assertEqual(len(rows), 20)
        self.assertEqual({r["wall"] for r in rows}, {"all", 1, 2.5, 5})
        for row in rows:
            self.assertGreaterEqual(row["unclear"], row["contacts"] + row["exits"])
        calm = price(108, wind=(0, 0))
        self.assertTrue(all(r["contacts"] == r["unclear"] == r["distance"] == 0 for r in calm))

    def test_paired_limits(self):
        rows = price(90)
        self.assertEqual(len(rows), 5)
        for a, b in zip(rows, rows[1:]):
            for key in ("exits", "contacts", "worst"):
                self.assertLessEqual(a[key], b[key])

    def test_tracker_flicker_in_a_recording(self):
        from lock_losses import spells
        samples = [(0, True), (1, False), (1.1, True), (1.3, False),
                   (1.4, True), (1.9, True), (2.2, False)]
        self.assertEqual(spells(samples), [(1, 1.4), (2.2, None)])
