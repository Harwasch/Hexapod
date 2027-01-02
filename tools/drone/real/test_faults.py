"""No input discovery. All test data are invented."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import score


class Tests(unittest.TestCase):
    def test_scan_transitions(self):
        # Reopened cell, including two old votes before the new obstruction.
        audit = {"targets": {0}}
        rows = [
            b"c 0 0 0 1 1 1 2",
            b"c 0 0 0 2 0 3",
            b"b 0 0 0",
            b"b 1 0 0",
            b"c 0 0 0 3 0 1",
            b"c 0 0 0 4 0 4",
            b"c 0 0 0 5 1 2 5",
            b"c 0 0 0 6 0 7",
            b"end 0",
        ]
        score.parse(rows, [], 0, audit)
        self.assertEqual(audit["blocked"], {(1, 0, 0)})
        self.assertEqual([x[0] for x in audit["votes"][0]], [3, 4, 5, 6])
        self.assertEqual(sum(len(x[2]) for x in audit["votes"][0]), 5)
        self.assertEqual(sum(x[1] for x in audit["votes"][0]), 1)


if __name__ == "__main__":
    unittest.main()
