"""Check the generated bot PR path locally. No hosted run is needed."""

import subprocess
import unittest

import yaml

from ci_changes import ROOT, FAST, JOBS


class OperationsConfig(unittest.TestCase):
    def test_updates(self):
        data = yaml.safe_load((ROOT / ".github/dependabot.yml").read_text())
        self.assertEqual(data["version"], 2)
        updates = {x["package-ecosystem"]: x for x in data["updates"]}
        self.assertEqual(set(updates), {"npm", "uv", "github-actions"})
        for x in updates.values():
            self.assertEqual(x["open-pull-requests-limit"], 0)
            self.assertNotIn("target-branch", x)
        self.assertEqual(updates["npm"]["directory"], "/")
        self.assertEqual(updates["github-actions"]["directory"], "/")
        self.assertEqual(
            set(updates["uv"]["directories"]),
            {"/apps/api", "/hardware/arm", "/tools/*"},
        )

    def test_bot_fast_only(self):
        workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())
        (step,) = [
            s for s in workflow["jobs"]["changes"]["steps"] if s.get("id") == "filter"
        ]
        self.assertEqual(
            step["env"]["BOT_FAST"],
            "${{ vars.DEPENDABOT_FAST == 'true' && github.event.pull_request.user.login == 'dependabot[bot]' }}",
        )
        for enabled in ("true", "false"):
            for change in (
                "pnpm-lock.yaml",
                "apps/api/uv.lock",
                ".github/workflows/ci.yml",
                "tools/agent-kit/uv.lock",
            ):
                command = step["run"] + " --stdin"
                r = subprocess.run(
                    ["bash", "-ec", command],
                    env={
                        "BOT_FAST": enabled,
                        "DRAFT": "false",
                        "EVENT": "pull_request",
                        "PATH": "/usr/bin:/bin",
                    },
                    cwd=ROOT,
                    input=change + "\n",
                    text=True,
                    capture_output=True,
                    check=True,
                )
                ran = {job for job in JOBS if job + "=true" in r.stdout.splitlines()}
                if enabled == "true":
                    self.assertTrue(ran <= set(FAST))
                elif change == "pnpm-lock.yaml":
                    self.assertIn("web", ran)
