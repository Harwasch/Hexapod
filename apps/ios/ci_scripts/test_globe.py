"""Offline checks for generated bridge and bundle integration."""
import json
from pathlib import Path
import subprocess
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[3]


class GlobeTests(unittest.TestCase):
    def test_generated_contract(self):
        subprocess.run(["node", "apps/web/scripts/generate-globe-bridge.mjs", "--check"], cwd=ROOT, check=True)
        module = ROOT / "apps/ios/Modules/Globe"
        schema = json.loads((module / "Bridge/schema.json").read_text())
        fixtures = json.loads((module / "Tests/GlobeTests/Fixtures/messages.json").read_text())
        self.assertEqual(set(schema["messages"]), {f["type"] for f in fixtures})

    def test_both_build_paths_generate_resources_before_xcode(self):
        workflow = (ROOT / ".github/workflows/ios.yml").read_text()
        jobs = yaml.safe_load(workflow)["jobs"]
        self.assertEqual(workflow.count("bash apps/ios/ci_scripts/build_globe.sh"), 1)
        steps = jobs["globe"]["steps"]
        bundle = next(i for i, step in enumerate(steps) if step.get("name") == "Bundle local globe")
        share = next(i for i, step in enumerate(steps) if step.get("uses") == "actions/upload-artifact@v4")
        self.assertLess(bundle, share)
        cloud = (ROOT / "apps/ios/ci_scripts/ci_post_clone.sh").read_text()
        self.assertLess(cloud.index("build_globe.sh"), cloud.index("xcodegen generate"))
        package = (ROOT / "apps/ios/Modules/Globe/Package.swift").read_text()
        self.assertIn('.copy("Resources/GlobeWeb")', package)
        # The globe artifact must be uploaded from, and restored to, where the copy script writes it.
        copy = (ROOT / "apps/web/scripts/copy-globe-embed.mjs").read_text()
        target = "apps/ios/Modules/Globe/Sources/Globe/Resources/GlobeWeb"
        self.assertIn(target + "/", copy)
        self.assertFalse(any(s.get("with", {}).get("name") == "ios-globe-resources"
                             for s in jobs["ui-tests"]["steps"]))
        for name in ("globe", "app", "tests", "archive"):
            steps = jobs[name]["steps"]
            artifact = next(s for s in steps if s.get("with", {}).get("name") == "ios-globe-resources")
            action = "upload" if name == "globe" else "download"
            self.assertEqual(artifact["uses"], f"actions/{action}-artifact@v4")
            self.assertEqual(artifact["with"]["path"], target)
            if name == "globe":
                continue
            self.assertEqual(jobs[name]["needs"], ["app", "tests", "ui-tests"] if name == "archive" else "globe")
            build = next(i for i, step in enumerate(steps)
                         if any(cmd in step.get("run", "") for cmd in ("xcodegen generate", "packages.py test")))
            self.assertLess(steps.index(artifact), build)
