import json
import unittest

from linked_batch import activity


class ActivityTests(unittest.TestCase):
    def test_completed_per_flying_minute(self):
        ticks = [
            dict(flight="grounded"),
            dict(flight="flying", phase="hover", viewpoints=0),
            dict(flight="flying", phase="explore", viewpoints=1, settlingSeconds=0.05),
            dict(flight="flying", phase="hover", padWaitReason="shaft"),
            dict(flight="flying", phase="turn", returnReason="search", routeIssue="bend"),
            dict(flight="landing", viewpoints=4),
        ]
        self.assertEqual(
            activity(map(json.dumps, ticks)),
            ["1", "300.00", "0.05", "2", "search", "shaft", "bend"],
        )

    def test_missing_metrics_are_not_zero(self):
        self.assertEqual(activity([])[:3], ["—"] * 3)

    def test_only_first_condition_charged_to_exact_wish(self):
        from linked_batch import refusal_table

        row = dict(flight="flying", phase="turn", n=2, lock=True, reason="blocked",
                   causes=["FC direction", "visual brake"], request="turn+tilt", coarseAtTick=0.01)
        end = dict(row, phase="hover", visited=1, reason="explorer", coarseAtTick=0.03)
        blocked, turns, pics, views, gain = refusal_table(map(json.dumps, [row, end]))
        self.assertAlmostEqual(gain, 0.02)
        self.assertEqual((turns, pics, views), (1, 1, 1))
        self.assertEqual(blocked, {("FC direction", "turn+tilt"): 1})

    def test_one_safety_failure_is_visible_even_when_median_improves(self):
        from paired import compare

        base = [(10, True)] * 8
        metrics, delta, failures = compare(base, [(11, True)] * 7 + [(3, False)])
        self.assertEqual(metrics, [10, 11, 10, 3])
        self.assertEqual(delta, [1] * 7 + [-7])
        self.assertEqual(failures, [8])

    def test_private_copy_uses_receiver_and_unchanged_guard(self):
        import subprocess
        import tempfile
        from pathlib import Path
        from linked_batch import JOINED, stage_readings

        source = "apps/ios/Modules/DroneKit/Sources"
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for path in ["DroneKit/Neo2", "DroneSimulated"]:
                (root / path).mkdir(parents=True)
            guard = root / "DroneKit/FlightGuard.swift"
            guard.write_text("unchanged")
            aircraft = root / "DroneSimulated/SimulatedDrone.swift"
            aircraft.write_bytes(subprocess.check_output([
                "git", "show", f"{JOINED}:{source}/Simulated/SimulatedDrone.swift"
            ]))
            stage_readings(root, "DroneKit", JOINED)
            stage_readings(root, "DroneSimulated", JOINED)
            self.assertEqual(guard.read_text(), "unchanged")
            self.assertIn("readings.enqueue(", aircraft.read_text())
            self.assertIn("readings.receive(at: now)", aircraft.read_text())
            self.assertTrue((root / "DroneKit/Neo2/SimulatedReceiver.swift").exists())
            with self.assertRaises(ValueError):
                stage_readings(root, "DroneKit", "HEAD")

    def test_tick_fields_and_initializer_have_identical_order(self):
        import shutil
        import tempfile
        from pathlib import Path
        from linked_batch import instrument

        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "Sources/Compare"
            target.mkdir(parents=True)
            for name in ("Direction.swift", "Loss.swift"):
                shutil.copy(Path("tools/drone/e2e/Sources/Sortie") / name, target)
            instrument(Path(temp))
            code = (target / "Direction.swift").read_text()
            self.assertLess(code.index("let request: String"), code.index("let visited, routeCount"))
            self.assertLess(code.index("request: Refusal.request"), code.index("visited: (view."))

class LandingPairTests(unittest.TestCase):
    def test_only_matched_pilot_and_guard_can_be_compared(self):
        from paired import matched

        refs = dict(A="83fac3619", C="70fe4e803", S="70fe4e803", G="control", F="e9220f748")
        self.assertTrue(matched(refs, dict(refs, G="trial")))
        for key in "ACSF":
            self.assertFalse(matched(refs, dict(refs, **{key: "other"})))

    def test_native_harness_rejects_swapped_seeds_and_incomplete_ticks(self):
        import tempfile
        from pathlib import Path
        from paired import load

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            refs = dict(A="83fac3619", C="70fe4e803", S="70fe4e803", G="control", F="e9220f748")
            (root / "refs.json").write_text(json.dumps(refs))
            for seed in range(1, 9):
                folder = root / f"home-{seed}"
                folder.mkdir()
                flight = dict(seed=seed, delivery="phone", requestedSeconds=750, truncated=False,
                              tracker="DroneTracker", readings="realistic", time=1, contact=False,
                              landed=True, landingError=0.05, coarse=0.1)
                tick = dict(time=1, i=0, request="hover", error=0.01, allowance=0.1)
                (folder / "outcome.json").write_text(json.dumps(flight))
                (folder / "ticks.jsonl").write_text(json.dumps(tick))
            self.assertEqual(load(root)[1], [(10, True)] * 8)
            for key, value in [("seed", 6), ("readings", "perfect-readings"),
                               ("time", 2), ("requestedSeconds", 60)]:
                (folder / "outcome.json").write_text(json.dumps(dict(flight, **{key: value})))
                with self.assertRaises(ValueError):
                    load(root)
