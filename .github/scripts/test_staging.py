"""The test copy's rendered Fly configs and bootstrap (.github/scripts/staging.py)."""

from __future__ import annotations

import importlib
import os
import shutil
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))

import check_fly_toml  # noqa: E402
import staging  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]


class RenderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp())
        for source, _, _ in staging.CONFIGS:
            (self.dir / source).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / source, self.dir / source)
        self.paths = staging.render(self.dir)
        self.api, self.room, self.services = (tomllib.loads(p.read_text()) for p in self.paths)
        self.prod = tomllib.loads((ROOT / "fly.toml").read_text())

    def tearDown(self) -> None:
        shutil.rmtree(self.dir)

    def test_names_point_at_the_test_copy(self) -> None:
        self.assertEqual(self.api["app"], "twin-api-staging")
        self.assertEqual(self.room["app"], "hex-scene-room-staging")
        self.assertEqual(self.services["app"], "hex-scene-services-staging")
        self.assertEqual(
            self.services["env"]["API_BASE_URL"], "https://twin-api-staging.fly.dev/api/v1"
        )
        env = self.api["env"]
        self.assertEqual(env["APP_ENV"], "staging")
        self.assertEqual(env["LIVE_SERVICES_APP"], "hex-scene-services-staging")
        self.assertEqual(env["LIVE_ROOM_APP"], "hex-scene-room-staging")
        self.assertNotIn("API_PHONE_KEY_HASH", env)

    def test_everything_may_sleep_and_nothing_may_provision(self) -> None:
        self.assertTrue(check_fly_toml.may_sleep(self.api["http_service"]))
        self.assertEqual(check_fly_toml.problems(self.api), [])
        for flag in check_fly_toml.PROVISION_FLAGS:
            self.assertEqual(self.api["env"][flag], "false")

    def test_only_the_listed_lines_differ_from_production(self) -> None:
        """The test copy is production's config: same processes, machines, mounts."""
        for key in ("processes", "vm", "restart", "deploy", "build", "kill_timeout"):
            self.assertEqual(self.api[key], self.prod[key], key)
        changed = {k for k in self.prod["env"] if self.api["env"].get(k) != self.prod["env"][k]}
        self.assertEqual(changed, {"APP_ENV", "WORLD_API_MAY_SLEEP", "API_PHONE_KEY_HASH", "BACKUP_TO_STORAGE", "GLOBE_SITE_ORIGIN", "HOME_SITE_ORIGIN", "DESIGN_SITE_ORIGIN"})

    def test_a_production_change_that_breaks_a_pattern_fails_the_render(self) -> None:
        source = self.dir / "fly.toml"
        source.write_text(source.read_text().replace('app = "twin-api"', 'app = "twin-api-2"'))
        with self.assertRaises(SystemExit):
            staging.render(self.dir)


class ProvisionTests(unittest.TestCase):
    def environ(self) -> dict[str, str]:
        env = {name: f"value-{name.lower()}" for name in staging.API_SECRETS}
        env["STAGING_DATABASE_URL"] = "postgres://u:p@ep-x.neon.tech/twin"
        env["FLY_ORG"] = "worldops-staging"
        return env

    def test_secrets_are_rewritten_for_the_api(self) -> None:
        values = staging.staged_secrets(self.environ())
        self.assertEqual(
            values["DATABASE_URL"], "postgresql+psycopg://u:p@ep-x.neon.tech/twin?sslmode=require"
        )
        self.assertNotIn("SENTRY_DSN", values)

    def test_a_missing_secret_is_named(self) -> None:
        env = self.environ()
        del env["STAGING_API_WRITE_TOKEN"]
        with self.assertRaisesRegex(SystemExit, "STAGING_API_WRITE_TOKEN"):
            staging.staged_secrets(env)

    def test_refuses_the_personal_organization(self) -> None:
        for org in ("", "personal"):
            env = self.environ() | {"FLY_ORG": org}
            with mock.patch.object(staging, "fly") as fly, self.assertRaises(SystemExit):
                staging.provision(env)
            fly.assert_not_called()

    def test_creates_what_is_missing_and_stages_secrets_once(self) -> None:
        calls: list[tuple[str, ...]] = []
        stdin: list[str] = []

        def fly(*args: str, **kw: str | None) -> str:
            calls.append(args)
            if kw.get("stdin"):
                stdin.append(kw["stdin"] or "")
            return "[]" if "--json" in args else ""

        with mock.patch.object(staging, "fly", side_effect=fly):
            staging.provision(self.environ())
        self.assertIn(("apps", "create", "twin-api-staging", "--org", "worldops-staging"), calls)
        created = [c[2] for c in calls if c[:2] == ("volumes", "create")]
        self.assertEqual(sorted(created), ["twin_worker_data", "twin_worlds_data"])
        self.assertEqual(len(stdin), 1)
        self.assertIn("API_WRITE_TOKEN='value-staging_api_write_token'", stdin[0])


class SceneRoomStageTests(unittest.TestCase):
    def test_scene_room_targets_the_test_copy_when_asked(self) -> None:
        with mock.patch.dict(os.environ, {"DEPLOY_STAGE": "staging"}):
            import scene_room

            staged = importlib.reload(scene_room)
            self.assertEqual(staged.ROOM, "hex-scene-room-staging")
            self.assertEqual(staged.API, "twin-api-staging")
            self.assertEqual(staged.BASE, "https://twin-api-staging.fly.dev/api/v1")
            self.assertTrue(str(staged.SERVICES_CONFIG).endswith("fly.staging.toml"))
        production = importlib.reload(scene_room)
        self.assertEqual(production.ROOM, "hex-scene-room")
        self.assertEqual(production.BASE, "https://twin-api.fly.dev/api/v1")


if __name__ == "__main__":
    unittest.main()
