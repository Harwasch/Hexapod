from __future__ import annotations

import re
import subprocess
import sys
import unittest
from pathlib import Path

import pages_branch

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = (ROOT / ".github/workflows/deploy.yml").read_text()
WEB = WORKFLOW.split("\n  web:\n", 1)[1]


class PagesBranchTest(unittest.TestCase):
    def test_only_the_app_targets_reach_the_live_website(self) -> None:
        live = {t for t, b in pages_branch.BRANCHES.items() if b == "main"}
        self.assertEqual(live, {"web", "everything"})
        self.assertEqual(pages_branch.branch("globe"), "globe")
        self.assertEqual(pages_branch.branch("new-design"), "new-design")

    def test_an_unknown_target_stops_without_naming_a_branch(self) -> None:
        for target in ("", "main", "new-desing", "new-design ", "home"):
            done = subprocess.run(
                [sys.executable, pages_branch.__file__, target], capture_output=True, text=True
            )
            self.assertNotEqual(done.returncode, 0, target)
            self.assertEqual(done.stdout, "", target)

    def test_the_web_job_runs_for_exactly_the_listed_targets(self) -> None:
        condition = next(line for line in WEB.splitlines() if line.startswith("    if: "))
        named = set(re.findall(r"inputs\.target == '([^']+)'", condition))
        self.assertEqual(named, set(pages_branch.BRANCHES))

    def test_the_deploy_takes_its_branch_from_the_list(self) -> None:
        deploys = [line for line in WEB.splitlines() if "wrangler pages deploy --" in line]
        self.assertEqual(len(deploys), 1)
        self.assertIn('--branch "$branch"', deploys[0])
        self.assertIn('branch=$(python3 .github/scripts/pages_branch.py "$TARGET")', WEB)

    def test_the_preview_address_is_the_one_the_api_allows(self) -> None:
        origin = "https://new-design.twin-web-f57.pages.dev"
        self.assertIn(f'DESIGN_SITE_ORIGIN = "{origin}"', (ROOT / "fly.toml").read_text())
        self.assertIn(origin, WEB)


if __name__ == "__main__":
    unittest.main()
