"""Merge one quality.sh run into tools/bench/results/<label>.json (stdlib only).

    merge_quality.py <run dir> <results json>

Replaces only the `photoQuality`, `reconstruction`, `agent` and `upload` keys; every other
key of the core run is kept. A step whose output is missing stays {"value": null, "reason"}.
"""

import json
import sys
from datetime import UTC, datetime
from pathlib import Path


def read(path: Path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def null(reason: str) -> dict:
    return {"value": None, "reason": reason}


def tail(path: Path, n: int = 300) -> str:
    try:
        return path.read_text(errors="replace")[-n:]
    except OSError:
        return f"missing {path.name}"


def main() -> None:
    run, target = Path(sys.argv[1]), Path(sys.argv[2])
    result = read(target) or {}
    build = read(run / "photo" / "build.json")
    quality = read(run / "photo" / "quality.json")
    upload = read(run / "upload" / "upload.json")
    replay = read(run / "agent" / "replay.json")
    timeline = read(run / "agent" / "timeline.json")

    if quality:
        result["photoQuality"] = {
            k: quality[k]
            for k in (
                "method",
                "evalSize",
                "keyframes",
                "heldOut",
                "scored",
                "coverage",
                "live",
                "fast",
                "lpipsNet",
            )
        } | {
            "liveSource": "640x360 q88 keyframes from the .hexcap at the live keyframe rule (no LiveKit"
            " compression: an upper bound on the live photo)",
            "note": "higher PSNR/SSIM and lower LPIPS are better; per-frame rows in the run dir",
        }
        recorded = quality.get("recorded")
        result["photoQuality"]["recordedLive"] = (
            {k: v for k, v in recorded.items() if k != "frames"}
            if recorded
            else null("photo_quality.py ran without --recorded")
        )
    else:
        result["photoQuality"] = null(
            "photo_quality.py wrote nothing: " + tail(run / "photo" / "quality.log")
        )

    fast = build["fast"] if build else None
    result["reconstruction"] = {
        "fast": (
            {
                "method": "fullres_photo.build (the photo-fullres recipe, CPU only, threads=2) on the"
                " Office .hexcap, under heavy at 4 cores; bundle unpack excluded",
                "seconds": fast["wallS"],
                "unpackS": build["unpackS"],
                "keyframes": fast["stats"]["keyframes"],
                "tiles": fast["stats"]["tiles"],
                "splats": fast["stats"]["splats"],
                "decodeS": fast["stats"]["decodeS"],
                "fitS": fast["stats"]["fitS"],
                "outputSize": [fast["stats"]["outputWidth"], fast["stats"]["outputHeight"]],
                "heldOut": (
                    {
                        "psnr": quality["fast"]["psnr"],
                        "ssim": quality["fast"]["ssim"],
                        "lpips": quality["fast"]["lpips"],
                    }
                    if quality
                    else None
                ),
            }
            if fast
            else null("photo_build.py wrote nothing: " + tail(run / "photo" / "build.log"))
        ),
        "high": null(
            "Quality High (photo-reconstruct: gsplat training) runs only on Modal GPU. Its one cheap"
            " config, infra/modal/smoke_remote.py, trains on the synthetic tree (not this capture)"
            " against a target app that is not deployed (twin-pipeline-gsplat-upgrade-smoke) or, with"
            " --force-production, the production twin-pipeline app and R2 bucket. Deploying or"
            " writing production storage is outside a measurement run; $0 of Modal spent."
        ),
    }

    result["agent"] = {
        "timeToFirstCommitS": (
            {
                "value": timeline["firstAgentElementS"],
                "byLayer": timeline["firstAgentElementByLayerS"],
                "scanS": timeline["scanS"],
                "method": "recorded Office session 2026-12-23 (local dump): first agent/* element"
                " created_at minus scan started_at; not a rerun",
            }
            if timeline
            else null("office_dir.py wrote no timeline")
        ),
        "judge": (
            {
                "classical": replay["classical"],
                "training": replay["training"],
                "held": replay["held"],
                "versionsScored": len(replay["versions"]),
                "method": "python -m agent.replay <Office folder> (read-only, CPU LPIPS, EGL), the"
                " judge's own scorer; Modal not needed ($0)",
                "caveat": "the dump has no agent version history (agent/versions is API-only), so only"
                " the classical photo-mesh baseline is scored; 42 of 45 stored live keyframes are the"
                " pre-fix portrait images (apps/api keyframes.py) and agent.evidence reads them"
                " uncorrected, which dominates this score",
            }
            if replay
            else null("agent replay wrote nothing: " + tail(run / "agent" / "replay.log"))
        ),
    }

    result["upload"] = upload or null(
        "upload_bench.py wrote nothing: " + tail(run / "upload" / "bench.log")
    )
    result.setdefault("quality", {})["at"] = datetime.now(UTC).isoformat(timespec="seconds")
    result["quality"]["command"] = f"bash tools/bench/quality.sh {result.get('label', target.stem)}"
    target.write_text(json.dumps(result, indent=2) + "\n")
    print(
        json.dumps(
            {k: result[k] for k in ("photoQuality", "reconstruction", "agent", "upload")}, indent=2
        )
    )


if __name__ == "__main__":
    main()
