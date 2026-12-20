"""No network, Fly CLI, or credentials needed."""

import io
import json
import os
from contextlib import redirect_stdout
from pathlib import Path
import tempfile
import tomllib
import unittest
from unittest.mock import patch
from uuid import uuid4

import yaml

import scene_room as deploy

ROOT = Path(__file__).resolve().parents[2]


class RoomDeployTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.apps = {deploy.API}
        self.keys = {}
        self.ips = [{"Type": "shared_v4", "Address": "192.0.2.2"}]
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.output = Path(folder.name) / "output"
        self.token = uuid4().hex
        self.enterContext(
            patch.dict(
                os.environ, API_WRITE_TOKEN=self.token, GITHUB_OUTPUT=str(self.output)
            )
        )
        self.enterContext(patch.object(deploy, "fly", self.fake))

    def fake(self, family, command, *args):
        self.calls.append((family, command))
        if family == "apps":
            if command == "list":
                return json.dumps([{"Name": n} for n in self.apps])
            self.apps.add(args[0])
            return
        app = args[args.index("--app") + 1]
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
        self.assertIn("--stage", args)
        self.keys[app] = dict(arg.split("=", 1) for arg in args if "=" in arg)

    def test_bootstrap_and_repeat(self):
        log = io.StringIO()
        with redirect_stdout(log):
            deploy.provision("both")
            deploy.provision("both")
        self.assertEqual(self.calls.count(("ips", "allocate-v4")), 1)
        self.assertEqual(self.calls.count(("apps", "create")), 2)
        self.assertEqual(self.calls.count(("secrets", "set")), 4)
        self.assertEqual(self.output.read_text(), "ipv4=192.0.2.1\n" * 2)
        api = self.keys[deploy.API]
        key, secret = api["LIVEKIT_API_KEY"], api["LIVEKIT_API_SECRET"]
        self.assertEqual(self.keys[deploy.ROOM]["LIVEKIT_KEYS"], f"{key}: {secret}")
        self.assertEqual(self.keys[deploy.SERVICES]["API_WRITE_TOKEN"], self.token)
        self.assertNotIn(self.token, log.getvalue())
        for value in (key, secret):
            self.assertEqual(
                [line for line in log.getvalue().splitlines() if value in line],
                ["::add-mask::" + value],
            )

    def test_services_does_not_allocate_or_rotate(self):
        deploy.provision("services")
        self.assertEqual(set(self.keys), {deploy.SERVICES})
        self.assertNotIn(("ips", "allocate-v4"), self.calls)

    def test_incomplete_existing_install_does_not_rotate(self):
        self.keys[deploy.ROOM] = {"LIVEKIT_KEYS": uuid4().hex}
        with redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
            deploy.provision("room")
        self.assertNotIn(("secrets", "set"), self.calls)

    def test_dispatch_and_ports(self):
        flow = yaml.safe_load((ROOT / ".github/workflows/scene-room.yml").read_text())
        self.assertEqual(list(flow.get("on", flow.get(True))), ["workflow_dispatch", "workflow_call"])
        caller = yaml.safe_load((ROOT / ".github/workflows/deploy.yml").read_text())
        self.assertEqual(caller["jobs"]["scene-room"]["uses"], "./.github/workflows/scene-room.yml")
        steps = flow["jobs"]["deploy"]["steps"]
        self.assertIn("API_WRITE_TOKEN", steps[0]["run"])
        commands = [s["run"] for s in steps if "flyctl deploy" in s.get("run", "")]
        self.assertEqual(len(commands), 2)
        self.assertIn("livekit", commands[0])
        self.assertTrue(all("--ha=false" in c for c in commands))
        services = tomllib.loads((ROOT / "infra/scene-services/fly.toml").read_text())
        self.assertFalse({"services", "http_service"} & services.keys())
        self.assertEqual(services["env"]["API_BASE_URL"], deploy.BASE)
        room = tomllib.loads((ROOT / "infra/livekit/fly.toml").read_text())
        self.assertEqual(
            [
                (s["protocol"], s["internal_port"], s["ports"][0]["port"])
                for s in room["services"]
            ],
            [("tcp", 7880, 443), ("tcp", 7881, 7881), ("udp", 7882, 7882)],
        )
        cfg = yaml.safe_load(room["env"]["LIVEKIT_CONFIG"])
        self.assertFalse(cfg["rtc"]["use_external_ip"])
        self.assertEqual(cfg["rtc"]["ips"]["includes"], ["@LOCAL@/32"])
        self.assertEqual(cfg["rtc"]["node_ip"], "@PUBLIC@")
