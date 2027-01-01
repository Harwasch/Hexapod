import unittest

import numpy as np
from scipy.spatial.transform import Rotation
from score import classify, gap, parse


class Scoring(unittest.TestCase):
    def test_disjoint(self):
        answers = np.tile([0.3, 0, 0, 0, 0, 0, 0, 1, np.inf], (8, 1))
        answers[0, 1] = 0.2
        answers[1, 1] = 0.201
        answers[2, 1] = 0.1
        answers[2, 0] = 0.09
        answers[3, 4:8] = Rotation.from_euler("x", 0.09).as_quat()
        answers[4, 4:8] = Rotation.from_euler("y", 0.04).as_quat()
        answers[4, 8] = 0.03
        answers[5] = np.nan
        answers[7, 7] = -1
        s = classify(
            answers, (np.zeros((8, 3)), Rotation.identity(8), np.arange(8) != 6)
        )
        self.assertEqual(
            [
                np.flatnonzero(s[k]).tolist()
                for k in ["right", "silent", "wrong", "unknown", "over", "over_turn"]
            ],
            [[0, 7], [5], [1, 2, 3, 4], [6], [2], [4]],
        )

    def test_gap(self):
        self.assertAlmostEqual(
            gap([1.0, 1.1, 1.23, 1.34], [True, True, False, True]), 0.23
        )
        self.assertEqual(gap([1.0], [False]), 0)
        self.assertAlmostEqual(gap([1.0], [True]), 0.1)

    def test_partial(self):
        with self.assertRaises(AssertionError):
            parse(b"end 3", 4)
        self.assertTrue(np.isinf(parse(b"p 0 .1 0 0 0 0 0 0 1\nend 1", 1)[0, -1]))


if __name__ == "__main__":
    unittest.main()
