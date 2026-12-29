import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import app_capability
import app_links

HERE = Path(__file__).parent


class AppLinks(unittest.TestCase):
    def run_script(self, team: str, dist: str) -> None:
        env = {**os.environ, "APPLE_TEAM_ID": team}
        subprocess.run(
            [sys.executable, str(HERE / "app_links.py"), dist],
            env=env,
            check=True,
            capture_output=True,
        )

    def test_the_file_names_the_app_the_project_builds(self):
        with tempfile.TemporaryDirectory() as dist:
            self.run_script("TEAM123456", dist)
            written = json.loads((Path(dist) / app_links.PLACE).read_text())
        detail = written["applinks"]["details"][0]
        self.assertEqual(detail["appIDs"], ["TEAM123456." + app_links.BUNDLE_ID])
        project = (HERE.parents[1] / "apps/ios/project.yml").read_text()
        self.assertIn(f"HEX_BUNDLE_ID: {app_links.BUNDLE_ID}\n", project)
        self.assertIn("applinks:twin-web-f57.pages.dev", project)

    def test_only_a_link_with_a_code_opens_the_app(self):
        component = app_links.association("T")["applinks"]["details"][0]["components"]
        self.assertEqual(component, [{"/": "/scan", "#": "*/wo_pk_*/*"}])

    def test_without_a_team_nothing_is_written(self):
        with tempfile.TemporaryDirectory() as dist:
            self.run_script("", dist)
            self.assertEqual(list(Path(dist).iterdir()), [])


class Capability(unittest.TestCase):
    def ensure(self, have):
        sent = []

        def call(path, body):
            if body:
                sent.append((path, body["data"]))
                return {}
            if path.startswith("/bundleIds?"):
                rows = [("other", "com.harwasch.hex.uitests"), ("app", "com.harwasch.hex")]
                return {"data": [{"id": i, "attributes": {"identifier": n}} for i, n in rows]}
            self.assertEqual(path, "/bundleIds/app/bundleIdCapabilities")
            return {"data": [{"attributes": {"capabilityType": kind}} for kind in have]}

        return app_capability.ensure(call, "com.harwasch.hex"), sent

    def test_turned_on_once(self):
        turned_on, sent = self.ensure(["PUSH_NOTIFICATIONS"])
        self.assertTrue(turned_on)
        [(path, data)] = sent
        self.assertEqual(path, "/bundleIdCapabilities")
        self.assertEqual(data["relationships"]["bundleId"]["data"]["id"], "app")
        self.assertEqual(self.ensure(["ASSOCIATED_DOMAINS"]), (False, []))


if __name__ == "__main__":
    unittest.main()
