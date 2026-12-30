"""No network, Fly CLI, or credentials needed."""

import importlib.util
import io
import json
import os
import socket
import tempfile
import tomllib
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import scene_room as deploy
import yaml

ROOT = Path(__file__).resolve().parents[2]


class RoomDeployTests(unittest.TestCase):
    def setUp(self):
        # Tests read stdout for leaks, so keep Actions' masking lines out of it.
        env = patch.dict(deploy.os.environ, {"GITHUB_ACTIONS": ""})
        env.start()
        self.addCleanup(env.stop)
        self.calls = []
        self.apps = {deploy.API}
        self.keys = {}
        self.ips = [{"Type": "shared_v4", "Address": "192.0.2.2"}]
        self.machines = [{"ID": "iad1", "Region": "iad", "State": "stopped"}, {"ID": "sjc1", "Region": "sjc"}]
        self.fly_token = "FlyV1 fm2_" + uuid4().hex
        self.tokens_for = []
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.output = Path(folder.name) / "output"
        self.token = uuid4().hex
        self.enterContext(
            patch.dict(
                os.environ,
                API_WRITE_TOKEN=self.token,
                MODAL_TOKEN_ID="modal-id",
                MODAL_TOKEN_SECRET="modal-secret",
                WORLDLABS_API_KEY="",
                ATLAS_REAL_PHOTOS="false",
                GITHUB_OUTPUT=str(self.output),
            )
        )
        self.enterContext(patch.object(deploy, "fly", self.fake))

    def fake(self, family, command, *args, stdin=None):
        self.calls.append((family, command))
        if family == "apps":
            if command == "list":
                return json.dumps([{"Name": n} for n in self.apps])
            self.apps.add(args[0])
            return
        app = args[args.index("--app") + 1]
        if family == "machines":
            self.assertEqual(app, deploy.SERVICES)
            return json.dumps(self.machines)
        if family == "machine":
            self.assertEqual((command, app), ("destroy", deploy.SERVICES))
            self.assertNotIn("--force", args)
            self.machines = [m for m in self.machines if m["ID"] != args[0]]
            return ""
        if family == "tokens":
            self.assertEqual((command, args[0]), ("create", "deploy"))
            self.assertIn(app, (deploy.SERVICES, deploy.ROOM))
            self.tokens_for.append(app)
            return self.fly_token + app + "\n"
        if family == "ips":
            self.assertEqual(app, deploy.ROOM)
            if command == "list":
                return json.dumps(self.ips)
            self.assertEqual(command, "allocate-v4")
            self.assertNotIn("--shared", args)
            self.ips.append({"type": "v4", "address": "192.0.2.1"})
            return
        self.assertEqual(family, "secrets")
        if command == "list":
            return json.dumps([{"name": n} for n in self.keys.get(app, {})])
        if command == "unset":
            self.assertEqual(app, deploy.SERVICES)
            self.assertIn("--stage", args)
            for name in args[: args.index("--stage")]:
                del self.keys[app][name]
            return
        self.assertEqual(command, "import")
        self.assertIn("--stage", args)
        # Fly merges staged secrets into the app's existing ones.
        for line in stdin.splitlines():
            key, value = line.split("=", 1)
            self.assertTrue(value.startswith("'") and value.endswith("'"))
            self.keys.setdefault(app, {})[key] = value[1:-1]

    def test_relocation_requires_a_drained_services_machine(self):
        for state in ("started", "starting", "stopping", None):
            self.machines = [{"ID": "iad1", "Region": "iad", "State": state}]
            with self.assertRaises(SystemExit):
                deploy.relocate()
            self.assertNotIn(("machine", "destroy"), self.calls)

    def test_secrets_travel_only_over_stdin(self):
        with patch.object(deploy, "fly") as fly:
            deploy.stage(deploy.API, LIVE_ROOM_FLY_TOKEN=self.fly_token)
            self.assertEqual(fly.call_args.args, ("secrets", "import", "--stage", "--app", deploy.API))
            self.assertIn(self.fly_token, fly.call_args.kwargs["stdin"])
            with self.assertRaises(SystemExit):
                deploy.stage(deploy.API, LIVE_ROOM_FLY_TOKEN="invalid\nOTHER=x")

    def test_mask_only_inside_actions(self):
        for env, shown in (({"GITHUB_ACTIONS": "true"}, True), ({"GITHUB_ACTIONS": ""}, False)):
            log = io.StringIO()
            with patch.dict(deploy.os.environ, env), redirect_stdout(log):
                deploy.mask("s3cret")
            self.assertEqual("::add-mask::s3cret" in log.getvalue(), shown)
            self.assertEqual(log.getvalue().count("s3cret"), int(shown))

    def test_bootstrap_and_repeat(self):
        log = io.StringIO()
        with redirect_stdout(log):
            deploy.provision("both")
            deploy.provision("both")
        self.assertEqual(self.calls.count(("ips", "allocate-v4")), 1)
        self.assertEqual(self.calls.count(("apps", "create")), 2)
        # Room keys to API and room, write token to services twice, one wake token per app.
        self.assertEqual(self.calls.count(("secrets", "import")), 6)
        self.assertEqual(self.tokens_for, [deploy.SERVICES, deploy.ROOM])
        api = self.keys[deploy.API]
        for app, name in (
            (deploy.SERVICES, "LIVE_SERVICES_FLY_TOKEN"),
            (deploy.ROOM, "LIVE_ROOM_FLY_TOKEN"),
        ):
            token = self.fly_token + app
            self.assertEqual(api[name], token)
            self.assertNotIn(token, log.getvalue())
        self.assertEqual(self.machines, [{"ID": "sjc1", "Region": "sjc"}])
        self.assertEqual(self.output.read_text(), "ipv4=192.0.2.1\n" * 2)
        api = self.keys[deploy.API]
        key, secret = api["LIVEKIT_API_KEY"], api["LIVEKIT_API_SECRET"]
        self.assertEqual(self.keys[deploy.ROOM]["LIVEKIT_KEYS"], f"{key}: {secret}")
        # Never the founder's own token: it doesn't reach a customer's or a visitor's scan.
        services = self.keys[deploy.SERVICES]["API_WRITE_TOKEN"]
        self.assertEqual(services, deploy.live_service_key(self.token))
        self.assertNotEqual(services, self.token)
        # Under the camera worker's own names: nothing else there may spend GPU time.
        self.assertEqual(self.keys[deploy.SERVICES]["VISION_MODAL_TOKEN_ID"], "modal-id")
        self.assertEqual(self.keys[deploy.SERVICES]["VISION_MODAL_TOKEN_SECRET"], "modal-secret")
        self.assertNotIn("MODAL_TOKEN_ID", self.keys[deploy.SERVICES])
        for value in (services, self.token, "modal-secret"):
            self.assertNotIn(value, log.getvalue())
        for value in (key, secret):
            self.assertNotIn(value, log.getvalue())

    def test_real_photos_only_on_services_and_off_removes_prior_setting(self):
        with redirect_stdout(io.StringIO()), patch.dict(os.environ, WORLDLABS_API_KEY=uuid4().hex):
            with patch.dict(os.environ, ATLAS_REAL_PHOTOS="true"):
                deploy.provision("both")
            self.assertEqual(self.keys[deploy.SERVICES]["ATLAS_REAL_PHOTOS"], "on")
            for app in (deploy.API, deploy.ROOM):
                self.assertNotIn("ATLAS_REAL_PHOTOS", self.keys[app])
            deploy.provision("services")
            self.assertNotIn("ATLAS_REAL_PHOTOS", self.keys[deploy.SERVICES])
            self.assertIn("WORLDLABS_API_KEY", self.keys[deploy.SERVICES])

    def test_real_photos_require_a_key(self):
        with patch.dict(os.environ, ATLAS_REAL_PHOTOS="true"), self.assertRaisesRegex(
            SystemExit, "WORLDLABS_API_KEY"
        ):
            deploy.provision("services")
        self.assertFalse(self.calls)

    def test_staging_clears_real_photos_even_if_requested(self):
        self.keys[deploy.SERVICES] = {"ATLAS_REAL_PHOTOS": "on"}
        with patch.object(deploy, "STAGE", "-staging"), patch.dict(
            os.environ, WORLDLABS_API_KEY=uuid4().hex, ATLAS_REAL_PHOTOS="true"
        ):
            self.assertNotIn("ATLAS_REAL_PHOTOS", deploy.atlas())
        self.assertNotIn("ATLAS_REAL_PHOTOS", self.keys[deploy.SERVICES])

    def test_atlas_is_optional(self):
        with redirect_stdout(io.StringIO()):
            deploy.provision("both")
        self.assertNotIn(("secrets", "unset"), self.calls)
        settings = {"WORLDLABS_API_KEY", "ATLAS_USD_PER_PICTURE", "ATLAS_REAL_PHOTOS"}
        for values in self.keys.values():
            self.assertTrue(settings.isdisjoint(values))

    def test_omitting_a_previously_configured_key_disables_atlas(self):
        with redirect_stdout(io.StringIO()):
            with patch.dict(os.environ, WORLDLABS_API_KEY=uuid4().hex):
                deploy.provision("services")
            deploy.provision("services")
        self.assertNotIn("WORLDLABS_API_KEY", self.keys[deploy.SERVICES])
        self.assertNotIn("ATLAS_USD_PER_PICTURE", self.keys[deploy.SERVICES])
        self.assertIn("VISION_MODAL_TOKEN_ID", self.keys[deploy.SERVICES])

    def test_atlas_only_on_services(self):
        key = uuid4().hex
        log = io.StringIO()
        with (
            patch.dict(os.environ, WORLDLABS_API_KEY=key, GITHUB_ACTIONS="true"),
            redirect_stdout(log),
        ):
            deploy.provision("both")
        self.assertEqual(
            [line for line in log.getvalue().splitlines() if key in line],
            [f"::add-mask::{key}"],
        )
        self.assertEqual(self.keys[deploy.SERVICES]["WORLDLABS_API_KEY"], key)
        self.assertEqual(self.keys[deploy.SERVICES]["ATLAS_USD_PER_PICTURE"], "0.04")
        for app in (deploy.API, deploy.ROOM):
            self.assertNotIn("WORLDLABS_API_KEY", self.keys[app])
            self.assertNotIn("ATLAS_USD_PER_PICTURE", self.keys[app])
            self.assertNotIn(key, self.keys[app].values())
        for values in self.keys.values():
            self.assertNotIn("ATLAS_REAL_PHOTOS", values)

    def test_the_live_key_is_the_one_the_api_derives(self):
        # apps/api/tests/test_scan_lockdown.py holds the same pair.
        self.assertEqual(
            deploy.live_service_key("t" * 40),
            "eed32cc8d3ee625f7195ee22fd5b39e662db049e501e3275acc5c99415b3f1ba",
        )

    def test_no_deploy_without_the_gpu_login(self):
        with (
            patch.dict(os.environ, MODAL_TOKEN_SECRET=""),
            redirect_stdout(io.StringIO()),
            self.assertRaises(SystemExit),
        ):
            deploy.provision("services")
        self.assertNotIn(("secrets", "import"), self.calls)

    def test_services_does_not_allocate_or_rotate(self):
        kept = {"LIVE_SERVICES_FLY_TOKEN": "kept", "LIVE_ROOM_FLY_TOKEN": "kept"}
        self.keys[deploy.API] = dict(kept)
        with redirect_stdout(io.StringIO()):
            deploy.provision("services")
        self.assertEqual(set(self.keys), {deploy.API, deploy.SERVICES})
        self.assertEqual(self.keys[deploy.API], kept)
        self.assertNotIn(("ips", "allocate-v4"), self.calls)
        self.assertNotIn(("tokens", "create"), self.calls)

    def test_room_only_release_leaves_services_where_they_are(self):
        self.keys[deploy.ROOM] = {"LIVEKIT_KEYS": "k: s"}
        self.keys[deploy.API] = {
            "LIVEKIT_URL": "u",
            "LIVEKIT_API_KEY": "k",
            "LIVEKIT_API_SECRET": "s",
        }
        with redirect_stdout(io.StringIO()):
            deploy.provision("room")
        self.assertNotIn(("machine", "destroy"), self.calls)

    def test_incomplete_existing_install_does_not_rotate(self):
        self.keys[deploy.ROOM] = {"LIVEKIT_KEYS": uuid4().hex}
        with redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
            deploy.provision("room")
        self.assertNotIn(("secrets", "import"), self.calls)

    def test_optional_atlas_secret_only_in_provision_step(self):
        name = "WORLDLABS_API_KEY"
        secret = "${{ secrets.WORLDLABS_API_KEY }}"
        workflows = ROOT / ".github/workflows"
        caller = yaml.safe_load((workflows / "deploy.yml").read_text())
        self.assertEqual(caller["jobs"]["scene-room"]["secrets"][name], secret)
        flow = yaml.safe_load((workflows / "scene-room.yml").read_text())
        settings = flow.get("on", flow.get(True))["workflow_call"]["secrets"]
        self.assertIs(settings[name]["required"], False)
        staging = yaml.safe_load((workflows / "deploy-staging.yml").read_text())
        for workflow, job, expected in (
            (flow, "deploy", secret),
            (staging, "scene", "${{ secrets.STAGING_WORLDLABS_API_KEY }}"),
        ):
            steps = workflow["jobs"][job]["steps"]
            self.assertEqual(
                [(s["id"], s["env"][name]) for s in steps if name in s.get("env", {})],
                [("setup", expected)],
            )
        self.assertNotIn("ATLAS_REAL_PHOTOS", str(staging))
        for workflow in (flow, caller):
            for trigger in ("workflow_call", "workflow_dispatch"):
                setting = workflow.get("on", workflow.get(True))[trigger]["inputs"]["atlas_real_photos"]
                self.assertEqual(setting["type"], "boolean")
                self.assertIs(setting["default"], False)
        expr = "${{ inputs.atlas_real_photos }}"
        self.assertEqual(caller["jobs"]["scene-room"]["with"]["atlas_real_photos"], expr)
        setup = next(s for s in flow["jobs"]["deploy"]["steps"] if s.get("id") == "setup")
        self.assertEqual(setup["env"]["ATLAS_REAL_PHOTOS"], expr)

    def test_dispatch_and_ports(self):
        flow = yaml.safe_load((ROOT / ".github/workflows/scene-room.yml").read_text())
        self.assertEqual(
            list(flow.get("on", flow.get(True))), ["workflow_dispatch", "workflow_call"]
        )
        caller = yaml.safe_load((ROOT / ".github/workflows/deploy.yml").read_text())
        self.assertEqual(caller["jobs"]["scene-room"]["uses"], "./.github/workflows/scene-room.yml")
        steps = flow["jobs"]["deploy"]["steps"]
        self.assertIn("API_WRITE_TOKEN", steps[0]["run"])
        for step in steps:
            command = step.get("run", "")
            if any(v in command for v in ("scene_room.py", "flyctl deploy", "fly.dev/")):
                self.assertIn("inputs.cold_smoke", step["if"])
            if "scripts.prod_smoke" in command:
                self.assertIn("inputs.cold_smoke && secrets.FLY_API_TOKEN", step["env"]["FLY_API_TOKEN"])
                self.assertNotIn("FLY_API_TOKEN", command)
            if "uv sync" in command:
                self.assertNotIn("FLY_API_TOKEN", step.get("env", {}))
        commands = [s["run"] for s in steps if "flyctl deploy" in s.get("run", "")]
        self.assertEqual(len(commands), 2)
        self.assertIn("livekit", commands[0])
        self.assertTrue(all("--ha=false" in c for c in commands))
        services = tomllib.loads((ROOT / "infra/scene-services/fly.toml").read_text())
        self.assertFalse({"services", "http_service"} & services.keys())
        self.assertEqual(services["env"]["API_BASE_URL"], deploy.BASE)
        room = tomllib.loads((ROOT / "infra/livekit/fly.toml").read_text())
        self.assertEqual(services["primary_region"], room["primary_region"])
        self.assertEqual(
            [(s["protocol"], s["internal_port"], s["ports"][0]["port"]) for s in room["services"]],
            [("tcp", 7880, 443), ("tcp", 7881, 7881), ("udp", 7882, 7882)],
        )
        cfg = yaml.safe_load(room["env"]["LIVEKIT_CONFIG"])
        self.assertFalse(cfg["rtc"]["use_external_ip"])
        self.assertEqual(cfg["rtc"]["ips"]["includes"], ["@LOCAL@/32", "@PRIVATE@/128"])
        # IPv4 only: the 6PN host candidate must match no rewrite rule.
        self.assertEqual(cfg["rtc"]["node_ip"], "@PUBLIC@")


class IdleStopTests(unittest.TestCase):
    """Cost cap: both apps stop when idle and something defined starts them again."""

    def test_room_is_stopped_and_started_by_the_proxy(self):
        room = tomllib.loads((ROOT / "infra/livekit/fly.toml").read_text())
        tcp = [s for s in room["services"] if s["protocol"] == "tcp"]
        self.assertEqual(len(tcp), 2)
        for service in tcp:
            self.assertEqual(service["auto_stop_machines"], "stop")
            self.assertIs(service["auto_start_machines"], True)
            self.assertEqual(service["min_machines_running"], 0)
        # An auto-stop must not be undone by the restart policy.
        self.assertEqual([r["policy"] for r in room["restart"]], ["on-failure"])

    def test_services_exit_when_idle_and_stay_stopped(self):
        services = tomllib.loads((ROOT / "infra/scene-services/fly.toml").read_text())
        self.assertEqual(services["env"]["SERVICES_IDLE_EXIT_S"], "600")
        self.assertEqual([r["policy"] for r in services["restart"]], ["on-failure"])
        self.assertEqual(services["primary_region"], "sjc")


class RoomStartTests(unittest.TestCase):
    """infra/livekit/start.py renders the boot-time addresses into the config."""

    def setUp(self):
        spec = importlib.util.spec_from_file_location("room_start", ROOT / "infra/livekit/start.py")
        self.start = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.start)
        room = tomllib.loads((ROOT / "infra/livekit/fly.toml").read_text())
        self.template = room["env"]["LIVEKIT_CONFIG"]
        self.bound = []
        test = self

        class Probe:
            def __init__(self, family, kind):
                self.family = family

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def bind(self, address):
                test.bound.append((self.family, address))

        self.enterContext(patch.object(self.start.socket, "socket", Probe))
        self.enterContext(
            patch.object(self.start.socket, "gethostbyname", return_value="172.19.0.5")
        )

    def test_renders_public_local_and_6pn(self):
        out = self.start.configure(self.template, "188.93.149.225", "fdaa:0:1:a7b:4e9:b5b4:79c5:2")
        rtc = yaml.safe_load(out)["rtc"]
        self.assertNotIn("@", out)
        self.assertEqual(rtc["node_ip"], "188.93.149.225")
        self.assertEqual(
            rtc["ips"]["includes"], ["172.19.0.5/32", "fdaa:0:1:a7b:4e9:b5b4:79c5:2/128"]
        )
        self.assertEqual(
            self.bound,
            [
                (socket.AF_INET, ("172.19.0.5", 7882)),
                (socket.AF_INET6, ("fdaa:0:1:a7b:4e9:b5b4:79c5:2", 7882)),
            ],
        )

    def test_bad_6pn_address_keeps_the_public_room_up(self):
        for bad in (
            "2001:4860::1",
            "fe80::1",
            "10.0.0.1",
            "::1",
            "::",
            "::ffff:10.0.0.1",
            "fd00::1",
            "",
            None,
        ):
            with self.subTest(bad=bad):
                self.bound.clear()
                out = self.start.configure(self.template, "188.93.149.225", bad)
                rtc = yaml.safe_load(out)["rtc"]
                self.assertNotIn("@", out)
                self.assertEqual(rtc["ips"]["includes"], ["172.19.0.5/32"])
                self.assertEqual(self.bound, [(socket.AF_INET, ("172.19.0.5", 7882))])
