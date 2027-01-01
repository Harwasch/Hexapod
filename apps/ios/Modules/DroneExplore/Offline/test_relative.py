"""One-dimensional contact normal, with off-axis yaw and scale attacks."""

import math
import unittest

from relative import charges, replay


def envelope(then, now, drift, age, path, scale=0, lever=0, yaw=0, continuous=True):
    absolute = then + now
    if not continuous or age > 2:
        translation = absolute
    else:
        translation = min(absolute, drift * age + scale * path)
    return translation + 2 * lever * math.sin(abs(yaw) / 2)


class Attack(unittest.TestCase):
    def test_slide_and_reverse(self):
        for reverse in (True, False):
            for i in range(101):
                age = i / 50
                slide = 0.038 * (age if age <= 1 or not reverse else 2 - age)
                # Positive slide overstates the remaining gap.
                estimated_gap = 0.20 + slide
                self.assertLessEqual(
                    estimated_gap - envelope(0.1, 0.1, 0.038, age, 0), 0.20 + 1e-12
                )
        # Same endpoints would hide a 38 mm mid-leg error.
        self.assertGreater(0.20 + 0.038, 0.20 + 0)

    def test_alias_and_refind(self):
        offset = 0.18
        self.assertGreater(offset, envelope(0.1, 0.1, 0.038, 0.2, 0))
        self.assertLessEqual(
            offset, envelope(0.1, 0.1, 0.038, 0.2, 0, continuous=False)
        )
        # A false lock can also violate the absolute premise itself.
        self.assertGreater(2, envelope(0.1, 0.1, 0.038, 0.2, 0, continuous=False))

    def test_yaw_and_age(self):
        yaw = math.radians(2)
        lateral = 4 * math.sin(yaw)
        self.assertGreater(lateral, envelope(0.1, 0.1, 0, 1, 0))
        self.assertLessEqual(lateral, envelope(0.1, 0.1, 0, 1, 0, lever=4, yaw=yaw))
        self.assertLessEqual(0.19, envelope(0.1, 0.1, 0, 180, 0))
        # Delivery lag of 0.7 s is not an observation age of zero.
        self.assertGreater(0.024, envelope(0.1, 0.1, 0.038, 0, 0))
        self.assertLessEqual(0.024, envelope(0.1, 0.1, 0.038, 0.7, 0))

    def test_loop(self):
        # Opposite errors on opposite sides give 8 cm on a closed square.
        legs = [(2, 0), (0, 2), (-2, 0), (0, -2)]
        drift = sum(dx * scale for (dx, _), scale in zip(legs, [0.02, 0, -0.02, 0]))
        length = sum(math.hypot(*leg) for leg in legs)
        self.assertGreater(drift, envelope(0.1, 0.1, 0, 1, 0, scale=0.02))
        self.assertLessEqual(drift, envelope(0.1, 0.1, 0, 1, length, scale=0.02))

    def test_band(self):
        self.assertAlmostEqual(charges("today", 0.108, 0.089, 1, 0, 0, 0), 0.286)
        self.assertAlmostEqual(charges("both", 0.108, 0.089, 1, 0.09, 0, 0.08), 0.099)
        self.assertAlmostEqual(
            charges("relative", 0.108, 0.089, 1, math.inf, 0, 0.08), 0.286
        )
        self.assertIn((6, 0, 0), list(replay((0, 0, 0), (1, 0, 0), 1, 0.001)))
