import unittest
from math import atan2
from unittest.mock import Mock

from losses import Outcome, exposure, trial, weighted


class LossTests(unittest.TestCase):
    def test_people_pets_and_contact_are_distinct(self):
        self.assertEqual(exposure(0.35, 3, 0.5, 120, False), (0, 1, 1))
        self.assertEqual(exposure(0.2, 3, 0.4, 121, False), (0, 0, 1))
        self.assertEqual(exposure(0.2, 3, 0.5, 2, False), (0, 0, 0))
        self.assertEqual(exposure(0.35, 3, 0.4, 2, True), (0, 0, 0))
        self.assertEqual(exposure(0, 3, 0.01, 2, False), (0, 0, 0))

    def test_mix_weights_rates_instead_of_counts(self):
        safe = Outcome(False, 0, 0, (0, 0, 0), (0, 0, 0))
        hit = Outcome(True, 0, 1, (0, 0, 0), (0, 0, 0))
        groups = [[safe] * 10, [hit, safe], [hit]]
        rates = weighted(groups, (0.95, 0.04, 0.01))
        self.assertAlmostEqual(rates[0], 30)
        self.assertAlmostEqual(rates[-1], 0.03)

    def test_weak_hold_below_the_rounding_limit(self):
        # Trial 1616, with the same person present in all three scenarios.
        rng = Mock()
        rng.uniform.side_effect = [
            0.11954836175789652, atan2(-0.5980240849456016, 0.8014781305968217),
            4, 1.0300182455879021, 1.1876229187243608, 305.7034600515043,
            8.827052425203467,
        ]
        rng.choice.return_value = 0.35
        cases = {policy: event for _, policy, event in trial(1616, rng)}
        self.assertEqual(cases["Drift"], cases["Reserve"])
        self.assertAlmostEqual(cases["Drift"].outside, 13.998, places=3)
        self.assertEqual(cases["Drift"].people, (0, 0, 0))
        for policy in ("Immediate", "Search", "Drift + fence"):
            self.assertEqual(cases[policy].outside, 0)
            self.assertEqual(cases[policy].people, (1, 1, 1))
