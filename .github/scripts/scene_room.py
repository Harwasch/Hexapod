"""Idempotent Fly bootstrap for scene-room.yml. No credential leaves this step."""

import hashlib
import hmac
import json
import os
import secrets
import subprocess
import tomllib
from ipaddress import IPv4Address
from pathlib import Path

# DEPLOY_STAGE=staging (deploy-staging.yml) bootstraps the test copy's apps instead, from
# the configs .github/scripts/staging.py renders. Anything else is production.
STAGE = "-staging" if os.environ.get("DEPLOY_STAGE") == "staging" else ""
ROOM = "hex-scene-room" + STAGE
SERVICES = "hex-scene-services" + STAGE
API = "twin-api" + STAGE
BASE = f"https://{API}.fly.dev/api/v1"
SERVICES_CONFIG = (
    Path(__file__).resolve().parents[2]
    / f"infra/scene-services/fly{'.staging' if STAGE else ''}.toml"
)
# The API starts the idle-stopped machines with these (apps/api/app/services/live_wake.py):
# one deploy token per app, each scoped to that app only, never to twin-api.
WAKE_SECRETS = {SERVICES: "LIVE_SERVICES_FLY_TOKEN", ROOM: "LIVE_ROOM_FLY_TOKEN"}


def fly(*args, stdin=None):
    # No CLI output on failure either. Fly errors may contain the submitted data.
    result = subprocess.run(
        ["flyctl", *args], input=stdin, capture_output=True, text=True, check=False
    )
    if result.returncode:
        raise SystemExit(
            f"flyctl {args[0]} {args[1]} failed (exit {result.returncode})"
        )
    return result.stdout


def rows(*args):
    data = json.loads(fly(*args, "--json"))
    if data is None:
        return []
    if not isinstance(data, list):
        raise SystemExit("Unexpected Fly list response")
    return [{k.lower(): v for k, v in item.items()} for item in data]


def dedicated():
    for entry in rows("ips", "list", "--app", ROOM):
        if (
            entry["type"].lower() == "v4"
            and not entry.get("shared")
            and not entry.get("is_shared")
            and not entry.get("isshared")
        ):
            return str(IPv4Address(entry["address"]))
    return None


def mask(*values):
    # GitHub hides a value from all later log lines once told about it. Only inside
    # Actions: anywhere else this line would print the value itself.
    if os.environ.get("GITHUB_ACTIONS") == "true":
        for value in values:
            print(f"::add-mask::{value}", flush=True)


def stage(app, **values):
    # Single-quoted dotenv values preserve spaces in FlyV1 credentials. Keep secrets
    # out of process arguments, step output and workflow commands.
    if any(any(c in value for c in ("\r", "\n", "'", "\0")) for value in values.values()):
        raise SystemExit("Invalid staged credential")
    payload = "".join(f"{key}='{value}'\n" for key, value in values.items())
    fly("secrets", "import", "--stage", "--app", app, stdin=payload)


def services_region():
    config = tomllib.loads(SERVICES_CONFIG.read_text())
    if config.get("app") != SERVICES or not config.get("primary_region"):
        raise SystemExit("Invalid scene services deployment target")
    return config["primary_region"]


def relocate():
    """Move only drained services machines. A concurrent wake must veto destruction."""
    region = services_region()
    moving = [
        machine for machine in rows("machines", "list", "--app", SERVICES)
        if machine.get("region") and machine["region"] != region
    ]
    if any(machine.get("state") != "stopped" for machine in moving):
        raise SystemExit("Drain and stop out-of-region scene services before relocating")
    for machine in moving:
        fly("machine", "destroy", str(machine["id"]), "--app", SERVICES)
        print(f"Destroyed stopped services machine in {machine['region']}; deploy creates {region}")


def live_service_key(write_token):
    """What the live services sign in with: place routes only, but every owner's (the API's
    app/api/gate.py derives the same). The write token is the founder's, and with it a
    customer's or a visitor's scan would never get a builder."""
    return hmac.new(write_token.encode(), b"worldops live services", hashlib.sha256).hexdigest()


def vision_modal():
    """The Modal login for finding a browser camera's positions (tools/live/vision). Named for
    that one worker, so nothing else on the machine starts spending GPU time with it."""
    pair = {
        "VISION_MODAL_TOKEN_ID": os.environ.get("MODAL_TOKEN_ID"),
        "VISION_MODAL_TOKEN_SECRET": os.environ.get("MODAL_TOKEN_SECRET"),
    }
    if not all(pair.values()):
        if STAGE:
            return {}
        raise SystemExit("MODAL_TOKEN_ID and MODAL_TOKEN_SECRET required")
    mask(*pair.values())
    return pair


def atlas():
    key = os.environ.get("WORLDLABS_API_KEY")
    settings = {}
    if key:
        mask(key)
        settings = {"WORLDLABS_API_KEY": key, "ATLAS_USD_PER_PICTURE": "0.04"}
        if not STAGE and os.environ.get("ATLAS_REAL_PHOTOS") == "true":
            settings["ATLAS_REAL_PHOTOS"] = "on"
    # Fly merges imports. Explicitly remove any settings no longer requested.
    names = {row["name"] for row in rows("secrets", "list", "--app", SERVICES)}
    stale = names & {"WORLDLABS_API_KEY", "ATLAS_USD_PER_PICTURE", "ATLAS_REAL_PHOTOS"}
    stale.difference_update(settings)
    if stale:
        fly("secrets", "unset", *sorted(stale), "--stage", "--app", SERVICES)
    return settings


def wake_tokens():
    """Give the API one token per live app that may start its machines, once each."""
    names = {row["name"] for row in rows("secrets", "list", "--app", API)}
    for app, secret in WAKE_SECRETS.items():
        if secret in names:
            continue
        token = fly("tokens", "create", "deploy", "--app", app).strip()
        if not token:
            raise SystemExit(f"Empty {app} token")
        mask(token)
        stage(API, **{secret: token})
        print(f"{secret} staged. Deploy twin-api to activate pre-wake.")


def provision(target):
    if (
        os.environ.get("ATLAS_REAL_PHOTOS") == "true"
        and not os.environ.get("WORLDLABS_API_KEY", "").strip()
    ):
        raise SystemExit("atlas_real_photos requires WORLDLABS_API_KEY")
    apps = {row["name"] for row in rows("apps", "list")}
    if API not in apps:
        raise SystemExit(
            "Need organization access to twin-api and permission to create Fly apps"
        )
    for name in (ROOM, SERVICES):
        if name not in apps:
            org = os.getenv("FLY_ORG") or "personal"
            if STAGE and org == "personal":
                raise SystemExit("The test copy's apps belong in the staging organization")
            fly("apps", "create", name, "--org", org)
    bootstrap = False
    if target != "services":
        address = dedicated()
        if not address:
            fly("ips", "allocate-v4", "--app", ROOM, "--yes")
            address = dedicated()
        if not address:
            raise SystemExit("No dedicated room IPv4")
        print(f"Dedicated room IPv4 {address}")
        with open(os.environ["GITHUB_OUTPUT"], "a") as output:
            print(f"ipv4={address}", file=output)
        names = {row["name"] for row in rows("secrets", "list", "--app", ROOM)}
        if "LIVEKIT_KEYS" not in names:
            bootstrap = True
            key, secret = secrets.token_hex(16), secrets.token_hex(32)
            mask(key, secret)
            # Write the room last. An interrupted first bootstrap can safely start over.
            stage(
                API,
                LIVEKIT_URL=f"wss://{ROOM}.fly.dev",
                LIVEKIT_API_KEY=key,
                LIVEKIT_API_SECRET=secret,
            )
            stage(ROOM, LIVEKIT_KEYS=f"{key}: {secret}")
            print(
                "Room credentials staged. Deploy twin-api to activate the grant signer."
            )
        else:
            api_names = {row["name"] for row in rows("secrets", "list", "--app", API)}
            if (
                not {"LIVEKIT_URL", "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET"}
                <= api_names
            ):
                raise SystemExit(
                    "Room already keyed but API credentials missing. See rollback."
                )
    if target != "room" or bootstrap:
        key = live_service_key(os.environ["API_WRITE_TOKEN"])
        mask(key)
        stage(SERVICES, API_WRITE_TOKEN=key, API_BASE_URL=BASE, **vision_modal(), **atlas())
        wake_tokens()
        if target != "room":
            relocate()


if __name__ == "__main__":
    provision(os.environ["TARGET"])
