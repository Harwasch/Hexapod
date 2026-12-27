"""Private local room supervisor, with an isolated development PostGIS database."""

import argparse
import asyncio
import json
import os
import secrets
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen
from uuid import uuid4

from hub.config import generate
from link import post, scene_headers

ROOT = Path(__file__).resolve().parents[3]
API = ROOT / "apps/api"
BIN = Path.home() / ".cache/live-reality-tools"
DB = os.getenv(
    "LIVE_DEV_PG", f"postgresql://postgres@127.0.0.1:{os.getenv('LIVE_DEV_PG_PORT', '55441')}/"
)
PY = API / ".venv/bin/python"


def database(*args: str) -> None:
    subprocess.run([PY, Path(__file__).with_name("dev_database.py"), *args], check=True)


def port(kind: int = socket.SOCK_STREAM) -> int:
    # Signaling is local, but LiveKit binds ICE-TCP on the wildcard address
    # and ICE-UDP on multiple interfaces. Check all of them for conflicts.
    dual = socket.has_dualstack_ipv6()
    with socket.socket(socket.AF_INET6 if dual else socket.AF_INET, kind) as s:
        if dual:
            s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        s.bind(("", 0))
        return s.getsockname()[1]


def run() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("state", type=Path)
    parser.add_argument("--synthetic", action="store_true")
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--reality", action="store_true")
    parser.add_argument("--sim", action="store_true")
    parser.add_argument(
        "--no-workers", action="store_true", help="API, room and optional simulated phone only"
    )
    parser.add_argument("--sensors", type=Path, default=Path("hub/sensors.json"))
    parser.add_argument("--timeline", type=Path)
    args = parser.parse_args()
    if args.no_workers and (args.demo or args.reality):
        parser.error("demo and reality embed their own workers")
    state = args.state
    if args.reality or args.demo:
        args.synthetic = True
    name = os.getenv("LIVE_DEV_DB", "twin_live_dev")
    if args.synthetic and os.getenv("E2E_PORT") and not os.getenv("LIVE_DEV_DB"):
        name += f"_{int(os.environ['E2E_PORT'])}"
    os.environ["LIVE_DEV_DB"] = name
    children: list[subprocess.Popen] = []

    def start(command: list, **options: Any) -> None:
        options.setdefault("stderr", subprocess.DEVNULL)
        children.append(subprocess.Popen(command, **options))

    # Keep historical scenes across restarts. Never share the truncating pytest database.
    database()
    scene = None
    try:
        signal.signal(signal.SIGTERM, lambda *_: sys.exit())
        key = os.getenv("LIVEKIT_API_KEY") or secrets.token_hex(10)
        secret = os.getenv("LIVEKIT_API_SECRET") or secrets.token_hex(32)
        ports: set[int] = set()
        while len(ports) < 4:
            ports.add(port())
        http, ws, tcp, rtsp = ports
        url = f"http://127.0.0.1:{http}/api/v1"
        db = DB.replace("postgresql:", "postgresql+psycopg:") + name
        env = dict(
            os.environ,
            DATABASE_URL=db,
            ALEMBIC_DATABASE_URL=db,
            API_WRITE_TOKEN=os.getenv("API_WRITE_TOKEN", "") if args.no_workers else "",
            LIVEKIT_API_KEY=key,
            LIVEKIT_API_SECRET=secret,
            LIVEKIT_URL=f"ws://127.0.0.1:{ws}",
            API_CORS_ORIGINS=f"http://127.0.0.1:{os.getenv('E2E_PORT', '5173')},http://localhost:5173",
        )
        subprocess.run([PY, "-m", "alembic", "upgrade", "head"], cwd=API, env=env, check=True)
        start(
            [PY, "-m", "uvicorn", "app.main:app", "--port", str(http), "--no-access-log"],
            cwd=API,
            env=env,
        )
        config = (ROOT / "infra/livekit/local.yaml").read_text()
        config += f"  tcp_port: {tcp}\n  udp_port: {port(socket.SOCK_DGRAM)}\nport: {ws}\n"
        start(
            [BIN / "livekit-server"],
            env=dict(os.environ, LIVEKIT_CONFIG=config, LIVEKIT_KEYS=f"{key}: {secret}"),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        cameras = (
            []
            if args.reality or args.demo or args.no_workers
            else generate(args.sensors, state, rtsp, args.synthetic)
        )
        if not (args.reality or args.demo or args.no_workers):
            start(
                [BIN / "go2rtc", "-c", state / "go2rtc.json"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        for _ in range(150):
            try:
                with urlopen(url + "/health/live", timeout=1):
                    break
            except OSError:
                time.sleep(0.1)
        if not args.no_workers:
            os.environ.pop("API_WRITE_TOKEN", None)
        body = {"name": "Simulated living room" if args.no_workers and args.sim else "Living room"}
        if args.sim or args.demo:
            body["scanId"] = str(uuid4())
        scene = asyncio.run(post(url + "/scenes", body))["id"]
        path = url + "/scenes/" + scene
        if args.demo:
            start(
                [sys.executable, "-m", "sim.demo", path, state, "--interactive"], stderr=sys.stderr
            )
        elif args.reality:
            start([sys.executable, "-m", "sim.observe", path, state], stderr=sys.stderr)
        elif not args.no_workers:
            start([sys.executable, "-m", "hub", path, state / "cameras.json"])
            ready = state / "worker-ready"
            start([sys.executable, "-m", "buildup", path, "--ready", ready])
            for _ in range(150):
                if ready.exists():
                    ready.unlink()
                    break
                time.sleep(0.1)
            else:
                raise TimeoutError("Photo worker did not connect")
        if args.sim:
            command = [sys.executable, "-m", "sim", path, "--truth", str(state / "truth.json")]
            if args.timeline:
                command += ["--timeline", str(args.timeline)]
            start(command)
        for _ in range(100):
            if any(child.poll() is not None for child in children):
                raise RuntimeError("Room process failed during startup")
            with urlopen(
                Request(path + "/sensors", headers=scene_headers()), timeout=2
            ) as response:
                if len(json.load(response)) == (
                    3 if args.reality else len(cameras) + int(args.sim or args.demo)
                ):
                    break
            time.sleep(0.1)
        else:
            raise TimeoutError("Sensors did not register")
        (state / "ready.tmp").write_text(json.dumps({"api": url, "scene": scene}) + "\n")
        (state / "ready.tmp").rename(state / "ready")
        while not (state / "stop").exists():
            if any(child.poll() is not None for child in children):
                raise RuntimeError("Room process exited")
            time.sleep(0.2)
    finally:
        for child in reversed(children):
            child.terminate()
        for child in reversed(children):
            try:
                child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
        # LIVE_DEV_KEEP keeps the scene for measurements read after the room stops.
        if args.synthetic and scene is not None and not os.getenv("LIVE_DEV_KEEP"):
            database(scene)
        (state / "go2rtc.json").unlink(missing_ok=True)
        (state / "stopped").touch()


if __name__ == "__main__":
    run()
