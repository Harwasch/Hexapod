"""Gather one overnight.sh run's raw outputs into a single JSON (stdlib only).

    collect.py <run dir> <label> <out.json>

A metric that was not measured is {"value": null, "reason": "..."}, never a guess.
"""

import json
import math
import os
import platform
import re
import statistics
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path


def null(reason: str) -> dict:
    return {"value": None, "reason": reason}


def read_json(path: Path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def tail(path: Path, n: int = 400) -> str:
    try:
        return path.read_text(errors="replace")[-n:]
    except OSError:
        return "missing " + path.name


def bundle(run: Path) -> dict:
    text = (run / "bundle.txt").read_text() if (run / "bundle.txt").exists() else ""
    m = re.search(
        r"^scene\.html\s+JS\s+(\d+) files\s+([\d,]+) kB raw\s+([\d,]+) kB gz · CSS ([\d,]+) kB raw"
        r" ([\d,]+) kB gz",
        text,
        re.MULTILINE,
    )
    if not m:
        return null(
            "check-bundle output had no scene.html line: " + tail(run / "build.log")
        )
    n = [int(g.replace(",", "")) for g in m.groups()]
    return {
        "jsFiles": n[0],
        "jsRawKB": n[1],
        "jsGzipKB": n[2],
        "cssRawKB": n[3],
        "cssGzipKB": n[4],
        "totalRawKB": n[1] + n[3],
        "totalGzipKB": n[2] + n[4],
        "source": "node apps/web/scripts/check-bundle.mjs (static graph of scene.html)",
    }


def office(run: Path) -> dict:
    try:
        runs = [
            json.loads(x) for x in (run / "office.json").read_text().splitlines() if x
        ]
    except (OSError, ValueError):
        runs = []
    if not runs:
        return null("bench-office.spec.ts failed: " + tail(run / "office.log"))

    def med(get) -> float | None:
        values = [v for v in (get(d) for d in runs) if isinstance(v, (int, float))]
        return round(statistics.median(values), 1) if values else None

    first = runs[0]
    return {
        "place": f"Office (local read-only copy, {first['meshChunks']} mesh chunks,"
        f" {first['elements']} elements)",
        "build": "production (vite preview)",
        "runs": len(runs),
        "ttiMs": med(lambda d: d["tti"]),
        "interactiveMs": med(lambda d: d["interactiveMs"]),
        "firstContentfulPaintMs": med(lambda d: d["fcp"]),
        "firstSceneFrameMs": med(lambda d: d["marks"].get("canvas")),
        "firstMeshMs": med(lambda d: d["marks"].get("mesh")),
        "allMeshMs": med(lambda d: d["meshAllMs"]),
        "firstPhotoMs": med(lambda d: d["marks"].get("photo")),
        "firstSplatsMs": med(lambda d: d["marks"].get("splats")),
        "splatsSettledMs": med(lambda d: d["marks"].get("settled")),
        "longTasks": med(lambda d: d["longTasks"]),
        "longTaskMs": med(lambda d: d["longTaskMs"]),
        "jsHeapUsedMB": med(lambda d: d["heapUsedMB"]),
        "orbitFps": med(lambda d: d["orbitFps"]),
        "orbitFpsRange": [
            round(min(d["orbitFps"] for d in runs), 1),
            round(max(d["orbitFps"] for d in runs), 1),
        ],
        "orbitP95FrameMs": med(lambda d: d["orbitP95FrameMs"]),
        "note": "median of runs; headless Chromium, SwiftShader software WebGL, 1440x900;"
        " ms from navigation start",
    }


def buildup(run: Path) -> dict:
    lines = re.findall(
        r"^BUILDUP (\{.*\})$", tail(run / "buildup.log", 10**7), re.MULTILINE
    )
    if len(lines) < 2:
        return null(
            "scene-buildup.spec.ts did not print two BUILDUP lines: "
            + tail(run / "buildup.log")
        )
    cold, *warm = (json.loads(x) for x in lines)
    return {
        "cold": {"firstPhotoMs": cold["photo"], "firstSplatMs": cold["splat"]},
        "warm": {
            "firstPhotoMs": statistics.median(w["photo"] for w in warm),
            "firstSplatMs": statistics.median(w["splat"] for w in warm),
        },
        "raw": [cold, *warm],
        "note": "ms from the simulated phone's first frame; cold = first run on a fresh dev"
        " server, warm = median of the repeats",
    }


def save_lag(run: Path) -> dict:
    d = read_json(run / "save_lag.json")
    if not d:
        return null("save_lag.py failed: " + tail(run / "save_lag.log"))
    med = lambda k: sorted(s[k] for s in d)[len(d) // 2]
    return {
        "captureToSaveP50Ms": med("captureP50"),
        "captureToSaveP95Ms": med("captureP95"),
        "receiveToSaveP50Ms": med("p50"),
        "receiveToSaveP95Ms": med("p95"),
        "firstMeshMs": med("firstMeshMs"),
        "scenes": d,
        "note": "sim phone via scene-buildup runs; row created_at minus device_ms/received_ms; "
        "production reference: 38 s median",
    }


def live(run: Path) -> dict:
    """Pose and mesh latency per preset, from the spec's raw windows (SCENE_BENCH_RAW).

    Same arithmetic as tools/live/bench/report.mjs, but a topic with no samples in its
    window is reported with count 0 instead of failing the whole table.
    """
    raw = read_json(run / "live-raw.json")
    attempts = (run / "live-attempts.txt").read_text().strip() or "0"
    if not raw:
        last = run / f"live-{attempts}.log"
        return null("scene-live.spec.ts with SCENE_BENCH=1 failed: " + tail(last))

    def pct(values: list[float], f: float) -> float | None:
        ordered = sorted(values)
        return ordered[math.ceil(len(ordered) * f) - 1] if ordered else None

    presets: dict = {}
    for window in raw:
        for topic in ("pose", "mesh"):
            samples = [s for s in window["samples"] if s["topic"] == topic]
            row: dict = {"count": len(samples)}
            for name, get in (
                ("sendToDraw", lambda s: s["drawn"] - s["ms"]),
                ("receiveToDraw", lambda s: s["drawn"] - s["received"]),
                ("sendToReceive", lambda s: s["received"] - s["ms"]),
            ):
                values = [get(s) for s in samples]
                row[name + "P50"] = pct(values, 0.5)
                row[name + "P95"] = pct(values, 0.95)
            presets.setdefault(window["level"], {})[topic] = row
    return {
        "presets": presets,
        "attempts": int(attempts),
        "reportPassed": (run / "live.md").exists(),
        "note": "ms over a 10 s window per preset, loopback LiveKit, SwiftShader; send-to-draw ="
        " publisher stamp to first Three.js render after applying the packet (report.mjs);"
        " count 0 = no sample drawn inside the window",
    }


def api(run: Path) -> dict:
    d = read_json(run / "api.json")
    if not d:
        return null("api_bench.py failed: " + tail(run / "api.log"))
    return d


def main() -> None:
    run, label, out = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
    commit = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    dirty = bool(
        subprocess.run(
            ["git", "status", "--porcelain"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout
    )
    loads = {
        p.stem.removeprefix("uptime-"): p.read_text().strip()
        for p in sorted(run.glob("uptime-*.txt"))
    }
    result = {
        "label": label,
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "commit": commit + ("+dirty" if dirty else ""),
        "machine": {"host": platform.node(), "cpus": os.cpu_count(), "uptime": loads},
        "command": f"bash tools/bench/overnight.sh {label}",
        "web": {"bundle": bundle(run), "office": office(run)},
        "live": {
            "latency": live(run),
            "buildup": buildup(run),
            "meshSaveLag": save_lag(run),
        },
        "api": api(run),
        "upload": null(
            "API storage is S3 only (apps/api/app/storage: s3, null); the local path needs MinIO"
            " from infra/docker-compose.yml, and this machine has no docker or minio binary."
            " apps/ios/Modules/Upload needs an S3 endpoint too."
        ),
        "photoQuality": null(
            "PSNR/LPIPS on held-out frames is tools/pipeline/holdout_error.py, which needs CUDA"
            " (gsplat has no CPU rasteriser); GPU/Modal not allowed tonight"
        ),
        "reconstruction": null(
            "Fast/High reconstruction runs on GPU (Modal); not allowed tonight"
        ),
        "agent": null(
            "time to first committed version and judge score need the agent runtime (paid model"
            " calls) in tools/live/agent, which overnight workers must not touch"
        ),
    }
    out.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
