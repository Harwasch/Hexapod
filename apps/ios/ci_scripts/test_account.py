"""The app and the API must trust the same sign-in service."""

import re
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


class AccountTests(unittest.TestCase):
    def setUp(self):
        project = (ROOT / "apps/ios/project.yml").read_text()
        self.settings = dict(
            re.findall(r'^    (HEX_(?:AUTH_BASE_URL|SIGN_IN_PROVIDERS)): "?([^"\n]*)"?$', project, re.M)
        )

    def test_the_app_signs_in_where_the_api_checks(self):
        fly = tomllib.loads((ROOT / "fly.toml").read_text())
        self.assertEqual(
            self.settings["HEX_AUTH_BASE_URL"], fly["env"]["CUSTOMER_AUTH_BASE_URL"]
        )

    def test_google_never_shows_without_apple(self):
        # App Store guideline 4.8: a third-party sign-in needs a private one beside it.
        providers = self.settings["HEX_SIGN_IN_PROVIDERS"].split(",")
        self.assertTrue("google" not in providers or "apple" in providers)


if __name__ == "__main__":
    unittest.main()
