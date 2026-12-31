"""The test copy: Fly configs rendered from production's, and an idempotent bootstrap.

The test copy is production's three Fly apps under other names, in a Fly organization of
its own, on a Neon branch and R2 buckets of its own:

    twin-api           ->  twin-api-staging            (API, worker, research)
    hex-scene-room     ->  hex-scene-room-staging      (LiveKit)
    hex-scene-services ->  hex-scene-services-staging  (live builder)
    Pages main         ->  Pages branch `staging`      (staging.<project>.pages.dev)

**Rendered, never copied.** A second fly.toml kept by hand drifts from the first within
a week, and then the test copy passes what production refuses. So `render` reads each
production config and changes only what has to differ, each change matched exactly once
or the render fails: names, APP_ENV, and that everything may sleep (nobody is waiting on
the test copy, so it costs what it is used). The rendered files are written next to the
originals at deploy time and are not committed (.gitignore).

**Separate credentials.** The deploy token is for the staging organization only
(`fly tokens create org -o <staging org>`), so nothing this workflow holds can touch
production's apps. The API's secrets come from STAGING_* repository secrets; none of
production's is read.

Run:  python3 .github/scripts/staging.py render
      python3 .github/scripts/staging.py provision   (deploy-staging.yml, needs flyctl)
Test: python3 -m unittest discover -s .github/scripts
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SUFFIX = "-staging"
API = "twin-api" + SUFFIX
ROOM = "hex-scene-room" + SUFFIX
SERVICES = "hex-scene-services" + SUFFIX

#: (production config, rendered config, [(pattern, replacement), ...]). Each pattern is a
#: whole-line regex that must match exactly once.
CONFIGS: list[tuple[str, str, list[tuple[str, str]]]] = [
    (
        "fly.toml",
        "fly.staging.toml",
        [
            (r'app = "twin-api"', f'app = "{API}"'),
            (
                r'  APP_ENV = "production"',
                '  APP_ENV = "staging"\n'
                f'  LIVE_SERVICES_APP = "{SERVICES}"\n'
                f'  LIVE_ROOM_APP = "{ROOM}"',
            ),
            # The test copy's API may sleep: paid provisioning is off (check_fly_toml.py
            # refuses the combination otherwise), so the lease reaper has nothing to reap.
            (r'  WORLD_API_MAY_SLEEP = "false"', '  WORLD_API_MAY_SLEEP = "true"'),
            # The phone key is the test copy's own, set as a secret.
            (r'  API_PHONE_KEY_HASH = "[^"]*"', ""),
            # These three sites are production's; the test copy answers its own origins only.
            (r'  GLOBE_SITE_ORIGIN = "[^"]*"', ""),
            (r'  HOME_SITE_ORIGIN = "[^"]*"', ""),
            (r'  DESIGN_SITE_ORIGIN = "[^"]*"', ""),
            # Test scans are not worth keeping copies of.
            (r'  BACKUP_TO_STORAGE = "true"', '  BACKUP_TO_STORAGE = "false"'),
            (r'  auto_stop_machines = "off"', '  auto_stop_machines = "stop"'),
            (r"  min_machines_running = 1", "  min_machines_running = 0"),
            # Test scans are short; `fly volumes extend` grows it if one is not.
            (r'  initial_size = "20gb"', '  initial_size = "10gb"'),
        ],
    ),
    (
        "infra/livekit/fly.toml",
        "infra/livekit/fly.staging.toml",
        [(r'app = "hex-scene-room"', f'app = "{ROOM}"')],
    ),
    (
        "infra/scene-services/fly.toml",
        "infra/scene-services/fly.staging.toml",
        [
            (r'app = "hex-scene-services"', f'app = "{SERVICES}"'),
            (
                r'  API_BASE_URL = "https://twin-api\.fly\.dev/api/v1"',
                f'  API_BASE_URL = "https://{API}.fly.dev/api/v1"',
            ),
        ],
    ),
]


def render_text(text: str, changes: list[tuple[str, str]], source: str) -> str:
    for pattern, replacement in changes:
        regex = re.compile(f"^{pattern}$", re.MULTILINE)
        found = len(regex.findall(text))
        if found != 1:
            raise SystemExit(f"{source}: expected one line matching {pattern!r}, found {found}")
        text = regex.sub(lambda _: replacement, text)
    header = f"# Rendered from {source} by .github/scripts/staging.py. Do not edit.\n"
    return header + re.sub(r"\n{3,}", "\n\n", text)


def render(root: Path = ROOT) -> list[Path]:
    written = []
    for source, target, changes in CONFIGS:
        out = root / target
        out.write_text(render_text((root / source).read_text(), changes, source))
        written.append(out)
    return written


# --- provision ------------------------------------------------------------------------

#: Repository secret -> the API's Fly secret. Required unless marked optional.
API_SECRETS = {
    "STAGING_DATABASE_URL": "DATABASE_URL",
    "STAGING_API_WRITE_TOKEN": "API_WRITE_TOKEN",
    "STAGING_OBJECT_STORAGE_ENDPOINT_URL": "OBJECT_STORAGE_ENDPOINT_URL",
    "STAGING_OBJECT_STORAGE_BUCKET": "OBJECT_STORAGE_BUCKET",
    "STAGING_OBJECT_STORAGE_PUBLIC_BUCKET": "OBJECT_STORAGE_PUBLIC_BUCKET",
    "STAGING_OBJECT_STORAGE_PUBLIC_URL": "OBJECT_STORAGE_PUBLIC_URL",
    "STAGING_OBJECT_STORAGE_ACCESS_KEY": "OBJECT_STORAGE_ACCESS_KEY",
    "STAGING_OBJECT_STORAGE_SECRET_KEY": "OBJECT_STORAGE_SECRET_KEY",
    "STAGING_API_CORS_ORIGINS": "API_CORS_ORIGINS",
}
OPTIONAL_SECRETS = {
    "STAGING_API_PHONE_KEY_HASH": "API_PHONE_KEY_HASH",
    "STAGING_SENTRY_DSN": "SENTRY_DSN",
    "STAGING_MODAL_TOKEN_ID": "MODAL_TOKEN_ID",
    "STAGING_MODAL_TOKEN_SECRET": "MODAL_TOKEN_SECRET",
    "STAGING_BACKUP_BUCKET": "BACKUP_BUCKET",
    "STAGING_BACKUP_ACCESS_KEY": "BACKUP_ACCESS_KEY",
    "STAGING_BACKUP_SECRET_KEY": "BACKUP_SECRET_KEY",
}
VOLUMES = {"twin_worker_data": 10, "twin_worlds_data": 1}


def fly(*args: str, stdin: str | None = None) -> str:
    # No CLI output on failure: Fly errors may echo what was submitted.
    result = subprocess.run(["flyctl", *args], input=stdin, capture_output=True, text=True)
    if result.returncode:
        raise SystemExit(f"flyctl {' '.join(args[:2])} failed (exit {result.returncode})")
    return result.stdout


def rows(*args: str) -> list[dict]:
    data = json.loads(fly(*args, "--json") or "null") or []
    return [{k.lower(): v for k, v in item.items()} for item in data]


def mask(*values: str) -> None:
    if os.environ.get("GITHUB_ACTIONS") == "true":
        for value in values:
            print(f"::add-mask::{value}", flush=True)


def staged_secrets(environ: dict[str, str]) -> dict[str, str]:
    missing = [name for name in API_SECRETS if not environ.get(name)]
    if missing:
        raise SystemExit("Missing repository secrets: " + ", ".join(missing))
    values = {fly_name: environ[name] for name, fly_name in API_SECRETS.items()}
    values |= {f: environ[n] for n, f in OPTIONAL_SECRETS.items() if environ.get(n)}
    url = values["DATABASE_URL"]
    if url.startswith(("postgres://", "postgresql://")):
        url = "postgresql+psycopg://" + url.split("://", 1)[1]
    if "sslmode=" not in url:
        url += ("&" if "?" in url else "?") + "sslmode=require"
    values["DATABASE_URL"] = url
    for value in values.values():
        if any(c in value for c in ("\r", "\n", "'", "\0")):
            raise SystemExit("Invalid staged credential")
    return values


def provision(environ: dict[str, str]) -> None:
    org = environ.get("FLY_ORG") or ""
    if not org or org == "personal":
        raise SystemExit("FLY_ORG must name the staging organization, never personal")
    apps = {row["name"]: row for row in rows("apps", "list", "--org", org)}
    if API not in apps:
        fly("apps", "create", API, "--org", org)
    region = "iad"
    volumes = {row["name"] for row in rows("volumes", "list", "--app", API)}
    for name, size in VOLUMES.items():
        if name not in volumes:
            fly("volumes", "create", name, "--app", API, "--region", region,
                "--size", str(size), "--yes")
    values = staged_secrets(environ)
    mask(*values.values())
    payload = "".join(f"{key}='{value}'\n" for key, value in values.items())
    fly("secrets", "import", "--stage", "--app", API, stdin=payload)
    print(f"{API}: {len(values)} secrets staged; the deploy activates them.")


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else "render"
    if command == "render":
        for path in render():
            print(path.relative_to(ROOT))
    elif command == "provision":
        provision(dict(os.environ))
    else:
        raise SystemExit(f"unknown command {command}")
