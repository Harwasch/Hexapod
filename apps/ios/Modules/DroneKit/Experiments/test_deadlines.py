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

    def test_paired_limits(self):
        rows = price(90)
        self.assertEqual(len(rows), 5)
        for a, b in zip(rows, rows[1:]):
            for key in ("exits", "contacts", "worst"):
                self.assertLessEqual(a[key], b[key])
