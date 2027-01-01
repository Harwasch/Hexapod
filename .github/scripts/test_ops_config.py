"""Check the generated bot PR path locally. No hosted run is needed."""

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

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


class TeamsDeploy(unittest.TestCase):
    def test_api_and_web_use_the_same_switch_and_sign_in(self):
        for suffix in ["", "-staging"]:
            with self.subTest(suffix=suffix):
                path = ROOT / f".github/workflows/deploy{suffix}.yml"
                jobs = yaml.safe_load(path.read_text())["jobs"]
                api = next(
                    s for s in jobs["api"]["steps"] if s.get("name") == "fly deploy"
                )
                steps = jobs["web"]["steps"]
                build = next(s for s in steps if "@twin/web build" in s.get("run", ""))
                if suffix:
                    flag = "${{ vars.STAGING_VITE_ORGANIZATIONS }}"
                    self.assertEqual(build["env"].get("VITE_ORGANIZATIONS"), flag)
                    self.assertEqual(api["env"].get("ORGANIZATIONS"), flag)
                    self.assertIn('--env "ORGANIZATIONS=', api["run"])
                else:
                    self.assertNotIn("ORGANIZATIONS", api["run"] + str(api["env"]))
                    self.assertNotIn("VITE_ORGANIZATIONS", build["env"])
                self.assertIn("unset VITE_ORGANIZATIONS", build["run"])
                self.assertIn("CUSTOMER_AUTH_BASE_URL", build["run"])
                self.assertIn("export VITE_NEON_AUTH_URL=/neon-auth", build["run"])
                self.assertTrue(
                    any(
                        "NEON_AUTH_URL =" in s.get("run", "")
                        and "CUSTOMER_AUTH_BASE_URL" in s["run"]
                        for s in steps
                    )
                )

    def test_the_website_follows_the_committed_switch(self):
        path = ROOT / ".github/workflows/deploy.yml"
        steps = yaml.safe_load(path.read_text())["jobs"]["web"]["steps"]
        run = next(s["run"] for s in steps if "@twin/web build" in s.get("run", ""))
        lines = [x for x in run.splitlines() if "VITE_ORGANIZATIONS" in x]
        fly = (ROOT / "fly.toml").read_text()
        self.assertEqual(len(re.findall(r'^ *ORGANIZATIONS = "(?:true|false)"$', fly, re.M)), 1)
        for value in ["true", "false"]:
            with tempfile.TemporaryDirectory() as folder:
                text = re.sub(r'(?m)^( *ORGANIZATIONS = )".*"$', rf'\1"{value}"', fly)
                (Path(folder) / "fly.toml").write_text(text)
                script = "\n".join([*lines, 'echo "${VITE_ORGANIZATIONS-unset}"'])
                done = subprocess.run(
                    ["bash", "-e", "-c", script],
                    cwd=folder,
                    env=os.environ | {"VITE_ORGANIZATIONS": "stale"},
                    capture_output=True,
                    text=True,
                    check=True,
                )
                self.assertEqual(done.stdout.strip(), {"true": "true"}.get(value, "unset"))

    def test_matching_owners_takes_no_ids_and_writes_only_when_confirmed(self):
        path = ROOT / ".github/workflows/production-corrections.yml"
        steps = yaml.safe_load(path.read_text())["jobs"]["correct"]["steps"]
        script = next(s["run"] for s in steps if s.get("id") == "plan")

        def plan(**given):
            with tempfile.TemporaryDirectory() as folder:
                out = Path(folder) / "out"
                env = {"CORRECTION": "sync-organizations", "IDS": "", "UNDO": "false"}
                env |= {"APPLY": "false", "CONFIRM": "", "GITHUB_OUTPUT": str(out)} | given
                done = subprocess.run(
                    ["bash", "-c", script], env=os.environ | env, capture_output=True
                )
                return out.read_text() if done.returncode == 0 else None

        module = "module=app.scripts.sync_organizations\n"
        self.assertEqual(plan(), module + "flags=\n")
        self.assertIsNone(plan(APPLY="true"))
        self.assertEqual(
            plan(APPLY="true", CONFIRM="correct-production"), module + "flags= --apply\n"
        )
        one = "00000000-0000-4000-8000-000000000001"
        self.assertIsNone(plan(IDS=one))
        self.assertIsNone(plan(CORRECTION="photo-poses"))
        self.assertIn("--job " + one, plan(CORRECTION="photo-poses", IDS=one))
