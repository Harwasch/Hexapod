"""The iOS dispatch can select coverage, but cannot bypass the UI gate."""
from pathlib import Path
import unittest

import yaml


class IOSWorkflowTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[1] / "workflows/ios.yml"
        self.workflow = yaml.safe_load(path.read_text())

    def test_dispatch_selects_smoke_by_default(self):
        triggers = self.workflow.get("on", self.workflow.get(True))
        option = triggers["workflow_dispatch"]["inputs"]["full_ui_tests"]
        self.assertEqual(option["type"], "boolean")
        self.assertIs(option["default"], False)
        job = self.workflow["jobs"]["ui-tests"]
        runners = [step for step in job["steps"] if "--products" in step.get("run", "")]
        self.assertEqual(len(runners), 1)
        self.assertEqual(runners[0]["env"]["FULL_UI_TESTS"], "${{ inputs.full_ui_tests }}")
        self.assertFalse(runners[0].get("continue-on-error", False))
        self.assertNotIn("full_ui_tests", runners[0].get("if", ""))

    def test_simulator_boot_overlaps_product_transfer_and_gates_testing(self):
        job = self.workflow["jobs"]["ui-tests"]
        self.assertEqual(job["needs"], "app")
        steps = job["steps"]
        boot = next(s for s in steps if "--boot-only" in s.get("run", ""))
        fetch = next(s for s in steps if s.get("with", {}).get("name") == "ios-ui-products")
        restore = next(s for s in steps if s.get("name") == "Restore UI test products")
        wait = next(s for s in steps if s.get("name") == "Wait for simulator")
        run = next(s for s in steps if "--products" in s.get("run", ""))
        self.assertIn(" &\n", boot["run"])
        self.assertIn("--booted", run["run"])
        sequence = [boot, fetch, restore, wait, run]
        self.assertEqual(sequence, [s for s in steps if s in sequence])
        for step in sequence:
            self.assertNotIn("if", step)

    def test_package_coverage_defaults_to_checked_apple_tags(self):
        triggers = self.workflow.get("on", self.workflow.get(True))
        option = triggers["workflow_dispatch"]["inputs"]["full_package_tests"]
        self.assertEqual(option["type"], "boolean")
        self.assertIs(option["default"], False)
        jobs = self.workflow["jobs"]
        check = next(s for s in jobs["globe"]["steps"] if "packages.py check" in s.get("run", ""))
        self.assertNotIn("if", check)
        tests = jobs["tests"]
        self.assertEqual(tests["needs"], "globe")
        self.assertNotIn("if", tests)
        self.assertIn("inputs.full_package_tests", tests["env"]["CACHE_SCOPE"])
        run = next(s for s in tests["steps"] if "packages.py test" in s.get("run", ""))
        self.assertIn("${{ inputs.full_package_tests && '--full' || '' }}", run["run"])
        self.assertNotIn("if", run)

    def test_both_suites_gate_testflight(self):
        jobs = self.workflow["jobs"]
        self.assertNotIn("if", jobs["ui-tests"])
        self.assertEqual(jobs["archive"]["needs"], "app")
        self.assertEqual(jobs["archive"]["if"], "${{ inputs.testflight }}")
        self.assertEqual(jobs["testflight"]["needs"], ["archive", "tests", "ui-tests"])
        self.assertEqual(jobs["testflight"]["if"], "${{ inputs.testflight && needs.archive.outputs.ready == 'true' }}")
        for name in ("tests", "ui-tests", "archive"):
            self.assertFalse(jobs[name].get("continue-on-error", False))
            self.assertFalse(any(step.get("continue-on-error") for step in jobs[name]["steps"]))
