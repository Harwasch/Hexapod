"""Simulated. Scoring regressions only. No renderer, tracker or mission loop."""

import csv
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from homes import compare
from passages import summarize
from survey import assess


class Scoring(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        sink = redirect_stdout(io.StringIO())
        sink.__enter__()
        self.addCleanup(sink.__exit__, None, None, None)

    def test_door_denominator(self):
        def flight(i, count, extra=False):
            seed, route = 101+i, i % 5
            with (self.root / f"{seed}-{route}.csv").open("w") as f:
                w = csv.writer(f)
                w.writerow("seed route n region lock error bound".split())
                for n in range(300 if route == 4 else 150):
                    w.writerow([seed, route, n, 1, int(n < count),
                                .21 if extra and n == 0 else .1, .2])

        with self.assertRaises(ValueError):
            summarize(self.root, True)
        for i in range(40):
            flight(i, 300)
        self.assertFalse(summarize(self.root, True))
        flight(23, 0)
        self.assertTrue(summarize(self.root, True))
        flight(23, 300, True)
        self.assertTrue(summarize(self.root, True))

    def test_return_and_deadline(self):
        (self.root / "outcome.json").write_text('{"readings":"realistic"}')
        with (self.root / "ticks.jsonl").open("w") as f:
            for i in range(7200):
                print(json.dumps(dict(n=i, time=.25+i/10, leg=0,
                                      body=dict(position=[0,5,0]))), file=f)

        def check(delay):
            with (self.root / "errors.jsonl").open("w") as f:
                for i in range(7200):
                    print(json.dumps(dict(n=i, leg=0, distance=i/10,
                                          lock=not 1800 <= i < 1800+delay,
                                          error=.1, bound=.2, ratio=.5)), file=f)
            return assess(self.root)
        self.assertTrue(check(50))
        self.assertFalse(check(51))

    def test_individual_home_regression(self):
        for branch in ("base", "candidate"):
            for seed in range(1, 9):
                folder = self.root / branch / f"home-{seed}"
                folder.mkdir(parents=True)
                (folder / "outcome.json").write_text(
                    '{"readings":"realistic","requestedSeconds":750}')
                (folder / "ticks.jsonl").write_text(
                    '{"n":0,"allowance":0.20,"error":0.05}\n')
        self.assertTrue(compare(self.root))
        (self.root / "candidate/home-8/ticks.jsonl").write_text('{"n":0}\n')
        self.assertFalse(compare(self.root))


if __name__ == "__main__":
    unittest.main()
