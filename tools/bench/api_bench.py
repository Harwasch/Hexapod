"""Time the API's main read routes against a local PostGIS seeded by the live sim runs.

Run with the API's interpreter (apps/api/.venv/bin/python), which has uvicorn, httpx, psycopg:

    api_bench.py <database name> <pg port> <out.json> [--n 200]

Starts one uvicorn on a free port with no write token (as tools/live/scripts/stack.py does),
picks the scene with the most previews, and times `n` sequential requests per route.
POST pairing/browser is rate limited per client (5/min); each request names its own client
through API_CLIENT_IP_HEADER so this measures the handler, not the limiter.
"""

import argparse
import json
import os
import socket
import statistics
import subprocess
import sys
import time
from pathlib import Path

import httpx
import psycopg

API = Path(__file__).resolve().parents[2] / "apps/api"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def pct(values: list[float], f: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, int(-(-len(ordered) * f // 1)) - 1)]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("db")
    parser.add_argument("pg_port")
    parser.add_argument("out", type=Path)
    parser.add_argument("--n", type=int, default=200)
    args = parser.parse_args()
    dsn = f"postgresql://postgres@127.0.0.1:{args.pg_port}/{args.db}"
    with psycopg.connect(dsn) as db:
        row = db.execute(
            "SELECT scene_id, count(*) FROM scene_previews GROUP BY 1 ORDER BY 2 DESC LIMIT 1"
        ).fetchone()
        if row is None:
            raise SystemExit("No scene with previews; run the live sims first")
        scene = row[0]
        # Largest first; the thumbnail route takes only photo previews, so the first version it
        # answers 200 for is used for both preview and thumbnail.
        versions = [
            v
            for (v,) in db.execute(
                "SELECT version FROM scene_previews WHERE scene_id = %s"
                " ORDER BY octet_length(content) DESC",
                (scene,),
            )
        ]
        scenes = db.execute("SELECT count(*) FROM scenes").fetchone()[0]
        elements = db.execute(
            "SELECT count(*) FROM scene_elements WHERE scene_id = %s", (scene,)
        ).fetchone()[0]
    port = free_port()
    url = dsn.replace("postgresql:", "postgresql+psycopg:")
    env = dict(
        os.environ,
        DATABASE_URL=url,
        ALEMBIC_DATABASE_URL=url,
        API_WRITE_TOKEN="",
        API_CLIENT_IP_HEADER="X-Bench-Client",
    )
    server = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--port",
            str(port),
            "--no-access-log",
        ],
        cwd=API,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base = f"http://127.0.0.1:{port}"
    routes = {
        "health": ("GET", "/api/v1/health"),
        "places_list": ("GET", "/api/v1/scenes"),
        "place_detail": ("GET", f"/api/v1/scenes/{scene}"),
        "scene_snapshot": ("GET", f"/api/v1/scenes/{scene}/snapshot"),
        "scene_preview": ("GET", ""),
        "scene_thumbnail": ("GET", ""),
        "pairing_browser": ("POST", "/api/v1/places/pairing/browser"),
    }
    result: dict = {
        "scene": str(scene),
        "sceneElements": elements,
        "scenes": scenes,
        "n": args.n,
        "routes": {},
    }
    try:
        with httpx.Client(base_url=base, timeout=30) as client:
            for _ in range(300):
                try:
                    if client.get("/api/v1/health/live").status_code == 200:
                        break
                except httpx.TransportError:
                    pass
                time.sleep(0.1)
            else:
                raise SystemExit("uvicorn did not start")
            version = next(
                (
                    v
                    for v in versions
                    if client.get(f"/api/v1/scenes/{scene}/thumbnail/{v}").status_code
                    == 200
                ),
                versions[0],
            )
            result["previewVersion"] = version
            routes["scene_preview"] = (
                "GET",
                f"/api/v1/scenes/{scene}/previews/{version}",
            )
            routes["scene_thumbnail"] = (
                "GET",
                f"/api/v1/scenes/{scene}/thumbnail/{version}",
            )
            for name, (method, path) in routes.items():
                times, codes = [], {}
                for i in range(args.n + 5):
                    headers = {"X-Bench-Client": f"10.9.{i // 250}.{i % 250}"}
                    t = time.perf_counter()
                    r = client.request(method, path, headers=headers)
                    ms = (time.perf_counter() - t) * 1000
                    if i >= 5:  # warm-up
                        times.append(ms)
                        codes[r.status_code] = codes.get(r.status_code, 0) + 1
                result["routes"][name] = {
                    "path": path,
                    "method": method,
                    "p50": round(statistics.median(times), 2),
                    "p95": round(pct(times, 0.95), 2),
                    "status": codes,
                    "bytes": len(r.content),
                }
    finally:
        server.terminate()
        server.wait(timeout=10)
    args.out.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
