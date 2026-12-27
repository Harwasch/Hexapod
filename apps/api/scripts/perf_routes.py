"""Time the routes the web /scene app calls when it opens, against a throwaway database.

    DATABASE_URL=postgresql+psycopg://twin@127.0.0.1:55470/twin_perf \
        uv run python scripts/perf_routes.py --out before.json

What it does, in order:

1. Seeds a realistic dataset once (places with many visits, sensors, keyframe previews and
   their history), through the API's own write routes where it can, so the rows look like
   production's. A second run finds the marker place and reuses the data.
2. Starts `uvicorn app.main:app` on a free port and times its cold start: process spawn to
   the first 200 on `/healthz` and on `/api/v1/health` (the first database round trip).
3. Times each route the /scene app calls on open, sequentially over one keep-alive
   connection, and reports p50/p95 in milliseconds, the response size and, where the server
   sends one, the `Server-Timing` duration. Both credentials the app uses are measured:
   the operator token and a paired browser session (`hex_browser_...`).
4. Times "index open": the place list plus every cover thumbnail, six at a time as a
   browser does, which is what the owner waits for when /scene opens.

It refuses any database that is not on this machine. Compare two runs with `--compare`.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import os
import resource
import socket
import statistics
import struct
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import numpy as np
from PIL import Image
from sqlalchemy.engine import make_url

API_DIR = Path(__file__).resolve().parents[1]
MARKER = "perf-seed"
WRITE_TOKEN = "perf-write-token-0123456789abcdef"  # noqa: S105 - throwaway local server only
BROWSER_TOKEN = "hex_browser_perf-browser-token-0123456789"  # noqa: S105
PHONE_KEY = "perf-phone-key"
DEVICE = "d" * 64
IDENTITY = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0]


def out(line: str) -> None:
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


def database_url() -> str:
    url = os.environ.get("DATABASE_URL", "")
    host = make_url(url).host if url else None
    if host not in {"127.0.0.1", "localhost", "::1"}:
        raise SystemExit("DATABASE_URL must name a throwaway database on this machine.")
    return url


def phone_key_hash() -> str:
    from app.services.phone_key import hash_key

    return hash_key(PHONE_KEY, salt=b"perf-salt-000000")


def server_env(url: str) -> dict[str, str]:
    env = dict(os.environ)
    env.update(
        {
            "DATABASE_URL": url,
            "API_WRITE_TOKEN": WRITE_TOKEN,
            "API_PHONE_KEY_HASH": phone_key_hash(),
            "APP_ENV": "development",
            # Measure this code, not a developer's .env: these are the settings it reads.
            "LIVEKIT_URL": "",
            "SENTRY_DSN": "",
            "OBJECT_STORAGE_BUCKET": "",
            "OBJECT_STORAGE_ENDPOINT_URL": "",
        }
    )
    return env


def keyframe(rng: np.random.Generator, width: int, height: int) -> bytes:
    """A stored T2KF keyframe: header, 80x60 depth, JPEG of `width` x `height`."""
    # Smooth content compresses like a photo; pure noise would be several times larger.
    base = rng.integers(0, 256, (height // 16 + 1, width // 16 + 1, 3), np.uint8)
    rgb = Image.fromarray(base).resize((width, height), Image.Resampling.BILINEAR)
    jpeg = io.BytesIO()
    rgb.save(jpeg, "JPEG", quality=85)
    head = struct.pack("<4sHH4f", b"T2KF", 80, 60, 0.72, 1.28, 0.5, 0.5)
    return head + struct.pack("<H", 3000) * 4800 + jpeg.getvalue()


def seed(url: str, places: int, visits: int, frames: int, width: int = 960) -> None:
    os.environ.update(server_env(url))
    from fastapi.testclient import TestClient
    from sqlalchemy import select, text

    from app.config import get_settings
    from app.db import get_session_factory
    from app.main import create_app
    from app.models.base import utcnow
    from app.models.scene import BrowserSession, PhonePlace, Scene, SceneScan, Sensor
    from app.services import browser_pairing

    get_settings.cache_clear()
    factory = get_session_factory(url)
    with factory() as db:
        seeded = db.scalar(select(Scene.id).where(Scene.name == MARKER)) is not None
        if seeded and db.scalar(select(BrowserSession.id).where(BrowserSession.label == "perf")):
            out("seed: reusing existing dataset")
            return
        # A seed that stopped part-way: start again on this throwaway database.
        db.execute(text("TRUNCATE scenes, browser_sessions CASCADE"))
        db.commit()
    rng = np.random.default_rng(7)
    client = TestClient(create_app())
    client.headers["Authorization"] = "Bearer " + WRITE_TOKEN
    started = time.perf_counter()
    for index in range(places):
        name = MARKER if index == 0 else f"Perf place {index}"
        scene = client.post("/api/v1/scenes", json={"name": name}).json()
        scene_id = UUID(scene["id"])
        path = f"/api/v1/scenes/{scene_id}"
        with factory() as db:
            head = db.get(Scene, scene_id)
            assert head is not None
            head.phone_owned = True
            now = utcnow()
            # One phone sensor per visit, as the phone flow registers them.
            sensors: list[str] = []
            for n in range(visits):
                sensor_row = Sensor(
                    id=uuid4(),
                    scene_id=scene_id,
                    kind="phone",
                    simulated=False,
                    name=f"Phone {n}",
                    registered_at=now - timedelta(hours=visits - n),
                )
                db.add(sensor_row)
                db.flush()
                sensors.append(str(sensor_row.id))
                db.add(
                    SceneScan(
                        id=uuid4(),
                        scene_id=scene_id,
                        sensor_id=sensor_row.id,
                        started_at=now - timedelta(hours=visits - n),
                        stopped_at=now - timedelta(hours=visits - n, minutes=-5),
                        result="new" if n == 0 else "matched",
                        quality="fast",
                    )
                )
            db.add(PhonePlace(device_hash=DEVICE, scene_id=scene_id, paired=True))
            db.commit()
        for n in range(frames):
            sensor = sensors[n % len(sensors)]
            element_id = f"kf:{sensor}:{1_798_000_000_000 + n}"
            blob = keyframe(rng, width, width * 3 // 4)
            body = {
                "op": "upsert",
                "expectedVersion": 0,
                "previewBase64": base64.b64encode(blob).decode(),
                "element": {
                    "id": element_id,
                    "class": "keyframe",
                    "layer": "photo",
                    "pose": [n * 0.1, 0, 0, *IDENTITY[3:]],
                    "bounds": [0, 0, 0, 1, 1, 1],
                    "provenance": "observed",
                    "evidenceRefs": [element_id],
                },
            }
            response = client.post(path + "/versions", json=body)
            assert response.status_code == 200, response.text
        for n in range(frames // 3):
            body = {
                "op": "upsert",
                "element": {
                    "id": f"obj:{n}",
                    "class": "chair",
                    "layer": "objects",
                    "pose": IDENTITY,
                    "bounds": [0, 0, 0, 1, 1, 1],
                    "provenance": "inferred",
                    "evidenceRefs": [],
                },
            }
            assert client.post(path + "/versions", json=body).status_code == 200
    with factory() as db:
        db.add(
            BrowserSession(
                label="perf",
                device_hash=DEVICE,
                token_hash=browser_pairing.digest("token", BROWSER_TOKEN),
                issued_at=utcnow(),
                expires_at=utcnow(),
            )
        )
        db.commit()
        out(
            f"seed: {places} places, {visits} visits and {frames} previews each, "
            f"{db.query(Sensor).count()} sensors, in {time.perf_counter() - started:.1f} s"
        )


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port


def wait_for(url: str, deadline: float) -> float:
    while time.perf_counter() < deadline:
        try:
            if httpx.get(url, timeout=1.0).status_code == 200:
                return time.perf_counter()
        except httpx.HTTPError:
            pass
        time.sleep(0.02)
    raise SystemExit(f"server did not answer {url}")


def start_server(url: str, port: int) -> tuple[subprocess.Popen[bytes], dict[str, float]]:
    command = [
        sys.executable,
        "-m",
        "uvicorn",
        "app.main:app",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--log-level",
        "warning",
    ]
    spawned = time.perf_counter()
    process = subprocess.Popen(command, cwd=API_DIR, env=server_env(url))  # noqa: S603
    base = f"http://127.0.0.1:{port}"
    live = wait_for(base + "/healthz", spawned + 120)
    health = wait_for(base + "/api/v1/health", spawned + 120)
    # What the first visitor after a deploy or restart waits for, on a server that is up.
    started = time.perf_counter()
    first = httpx.get(
        base + "/api/v1/scenes", headers={"Authorization": "Bearer " + WRITE_TOKEN}, timeout=60
    )
    assert first.status_code == 200, first.text
    return process, {
        "first_healthz_ms": (live - spawned) * 1000,
        "first_health_db_ms": (health - spawned) * 1000,
        "first_place_list_ms": (time.perf_counter() - started) * 1000,
    }


def percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(fraction * (len(ordered) - 1)))]


def timed(client: httpx.Client, method: str, path: str, runs: int, **kwargs: Any) -> dict[str, Any]:
    samples: list[float] = []
    server: list[float] = []
    size = wire = 0
    status = 0
    first = 0.0
    for run in range(runs):
        started = time.perf_counter()
        response = client.request(method, path, **kwargs)
        elapsed = (time.perf_counter() - started) * 1000
        if run == 0:
            first = elapsed
        samples.append(elapsed)
        status, size = response.status_code, len(response.content)
        wire = response.num_bytes_downloaded
        timing = response.headers.get("server-timing", "")
        if "dur=" in timing:
            server.append(float(timing.split("dur=")[1].split(",")[0]))
    return {
        "status": status,
        "bytes": size,
        # As sent: smaller than `bytes` when the answer was compressed.
        "wire_bytes": wire,
        "first_ms": round(first, 2),
        "p50_ms": round(statistics.median(samples), 2),
        "p95_ms": round(percentile(samples, 0.95), 2),
        "server_p50_ms": round(statistics.median(server), 2) if server else None,
    }


def place_ids(client: httpx.Client) -> list[str]:
    rows = client.get("/api/v1/scenes").json()
    return [row["id"] for row in rows]


def index_open(base: str, token: str, rounds: int) -> dict[str, Any]:
    """The /scene index: the place list, then each cover, six requests at a time."""
    samples: list[float] = []
    headers = {"Authorization": "Bearer " + token}
    with httpx.Client(base_url=base, headers=headers, timeout=60) as client:
        for _ in range(rounds):
            started = time.perf_counter()
            rows = client.get("/api/v1/scenes").json()
            covers = [
                f"/api/v1/scenes/{row['id']}/thumbnail/{row['thumbnailVersion']}"
                for row in rows
                if row.get("thumbnailVersion")
            ]

            def fetch(path: str) -> int:
                return client.get(path).status_code

            with ThreadPoolExecutor(6) as pool:
                statuses = list(pool.map(fetch, covers))
            assert all(code == 200 for code in statuses), statuses
            samples.append((time.perf_counter() - started) * 1000)
    return {
        "covers": len(covers),
        "p50_ms": round(statistics.median(samples), 2),
        "p95_ms": round(percentile(samples, 0.95), 2),
    }


def scene_routes(client: Any) -> list[tuple[str, str, str]]:
    """What /scene asks for on open: index, then one place's room. `client` is an httpx
    client or a TestClient, already carrying its credential."""
    place_list = client.get("/api/v1/scenes").json()
    place = f"/api/v1/scenes/{place_list[0]['id']}"
    snapshot = client.get(place + "/snapshot").json()
    previews = sorted(int(e["version"]) for e in snapshot["elements"] if e["class"] == "keyframe")
    cover = place_list[0]["thumbnailVersion"]
    return [
        ("list places", "GET", "/api/v1/scenes"),
        ("place", "GET", place),
        ("snapshot", "GET", place + "/snapshot"),
        ("sensors", "GET", place + "/sensors"),
        ("lod manifest", "GET", place + "/lod"),
        ("agent status", "GET", place + "/agent"),
        ("agent enabled", "GET", place + "/agent/enabled"),
        ("thumbnail", "GET", f"{place}/thumbnail/{cover}"),
        ("preview", "GET", f"{place}/previews/{previews[0]}"),
        ("preview max=320", "GET", f"{place}/previews/{previews[1]}?max=320"),
    ]


def query_counts(url: str) -> dict[str, dict[str, int]]:
    """SQL statements per request, in process. Each costs a network round trip to Neon in
    production, which a local database hides: this is the number that scales with it."""
    os.environ.update(server_env(url))
    from fastapi.testclient import TestClient
    from sqlalchemy import event

    from app.config import get_settings
    from app.db import get_engine
    from app.main import create_app

    get_settings.cache_clear()
    engine = get_engine(None, 5)  # the key get_db uses (lru_cache is positional)
    statements: list[str] = []

    def record(*args: Any) -> None:
        statements.append(str(args[2]))

    found: dict[str, dict[str, int]] = {}
    for label, token in (("operator", WRITE_TOKEN), ("browser", BROWSER_TOKEN)):
        with TestClient(create_app()) as client:
            client.headers["Authorization"] = "Bearer " + token
            group: dict[str, int] = {}
            for name, method, path in scene_routes(client):
                client.request(method, path)
                event.listen(engine, "before_cursor_execute", record)
                statements.clear()
                try:
                    client.request(method, path)
                finally:
                    event.remove(engine, "before_cursor_execute", record)
                group[name] = len(statements)
            found[label] = group
    return found


def measure(base: str, runs: int) -> dict[str, Any]:
    results: dict[str, Any] = {}
    for label, token in (("operator", WRITE_TOKEN), ("browser", BROWSER_TOKEN)):
        headers = {"Authorization": "Bearer " + token}
        with httpx.Client(base_url=base, headers=headers, timeout=60) as client:
            group: dict[str, Any] = {}
            for name, method, path in scene_routes(client):
                group[name] = timed(client, method, path, runs)
            # Rate limited at a burst of 10; the app sends one per room open.
            group["live wake"] = timed(client, "POST", "/api/v1/live/wake", 4)
            results[label] = group
    with httpx.Client(base_url=base, timeout=60) as client:
        challenge = client.post("/api/v1/places/pairing/browser", json={}).json()
        body = {"pollToken": challenge["pollToken"]}
        # The poll bucket allows a burst of 10.
        results["pairing poll"] = timed(
            client, "POST", "/api/v1/places/pairing/browser/poll", 8, json=body
        )
    results["index open (operator)"] = index_open(base, WRITE_TOKEN, max(3, runs // 4))
    results["index open (browser)"] = index_open(base, BROWSER_TOKEN, max(3, runs // 4))
    return results


def import_time(runs: int = 3) -> dict[str, float]:
    """Seconds a fresh interpreter takes to import the API and the worker: the part of a
    Fly machine's cold start that is this code's own."""
    found: dict[str, float] = {}
    for name, module in (
        ("import_app_main_ms", "app.main"),
        ("import_worker_ms", "app.worker.loop"),
    ):
        samples, cpu = [], []
        for _ in range(runs):
            started = time.perf_counter()
            used = resource.getrusage(resource.RUSAGE_CHILDREN)
            subprocess.run(  # noqa: S603 - a fixed module name
                [sys.executable, "-c", f"import {module}"],
                cwd=API_DIR,
                env=server_env(database_url()),
                check=True,
            )
            after = resource.getrusage(resource.RUSAGE_CHILDREN)
            samples.append((time.perf_counter() - started) * 1000)
            # CPU seconds, which a busy shared machine inflates far less than wall time.
            cpu.append((after.ru_utime + after.ru_stime - used.ru_utime - used.ru_stime) * 1000)
        found[name] = round(statistics.median(samples), 1)
        found[name.replace("_ms", "_cpu_ms")] = round(statistics.median(cpu), 1)
    return found


def startup(url: str, runs: int) -> dict[str, float]:
    """Cold start only: the median over `runs` fresh servers, for a noisy shared machine."""
    samples: dict[str, list[float]] = {}
    for _ in range(runs):
        process, cold = start_server(url, free_port())
        process.terminate()
        process.wait(10)
        for key, value in cold.items():
            samples.setdefault(key, []).append(value)
    found = {key: round(statistics.median(values), 1) for key, values in samples.items()}
    return {**import_time(runs), **found}


def compare(before_path: Path, after_path: Path) -> None:
    before = json.loads(before_path.read_text())
    after = json.loads(after_path.read_text())

    def flat(data: dict[str, Any], prefix: str = "") -> dict[str, float]:
        found: dict[str, float] = {}
        for key, value in data.items():
            name = f"{prefix}{key}"
            if isinstance(value, dict):
                found.update(flat(value, name + " / "))
            elif isinstance(value, int | float) and (
                key.endswith(("_ms", "wire_bytes")) or name.startswith("queries")
            ):
                found[name] = float(value)
        return found

    left, right = flat(before), flat(after)
    out(f"{'measure':64} {'before':>10} {'after':>10}")
    for key in left:
        if key in right:
            out(f"{key:64} {left[key]:10.1f} {right[key]:10.1f}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--places", type=int, default=12)
    parser.add_argument("--visits", type=int, default=40)
    parser.add_argument("--frames", type=int, default=45)
    parser.add_argument("--runs", type=int, default=30)
    # Smaller photos keep a many-revision dataset (a long-lived place) to a sane size.
    parser.add_argument("--preview-width", type=int, default=960)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--compare", nargs=2, type=Path, metavar=("BEFORE", "AFTER"))
    parser.add_argument(
        "--startup-only", type=int, metavar="RUNS", help="time cold starts only, RUNS times"
    )
    args = parser.parse_args(argv)
    if args.compare:
        compare(*args.compare)
        return
    url = database_url()
    seed(url, args.places, args.visits, args.frames, args.preview_width)
    if args.startup_only:
        text = json.dumps({"startup": startup(url, args.startup_only)}, indent=2)
        out(text)
        if args.out:
            args.out.write_text(text + "\n")
        return
    results: dict[str, Any] = {"startup": import_time(), "queries": query_counts(url)}
    port = free_port()
    process, cold = start_server(url, port)
    results["startup"].update({key: round(value, 1) for key, value in cold.items()})
    try:
        base = f"http://127.0.0.1:{port}"
        results.update(measure(base, args.runs))
    finally:
        process.terminate()
        process.wait(10)
    text = json.dumps(results, indent=2)
    out(text)
    if args.out:
        args.out.write_text(text + "\n")


if __name__ == "__main__":
    main()
