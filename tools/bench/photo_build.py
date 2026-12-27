"""Build the Photo layer of one capture the way production does, at live and Fast sizes.

    tools/pipeline/.venv/bin/python tools/bench/photo_build.py <capture.hexcap> <work dir>

Runs `fullres_photo.build` (the photo-fullres recipe's only stage, CPU) on the capture
twice, with the recipe's parameters:

* `fast/`: the recipe as it ships (max_edge 1920, JPEG 90), timed: this is the Quality
  Fast reconstruction;
* `live/`: the same keyframes at the live worker's size (640 px wide, 640x360 from 16:9)
  and its JPEG quality (88). The live worker picks keyframes by the same rule from the
  same ARKit poses and depth; what it cannot see is the full frame. LiveKit's own video
  compression is not reproduced, so this is an upper bound on live photo quality.

Writes `<work>/build.json` with the Fast stage's time and metrics. The unpacked bundle is
kept under `<work>/bundle` between runs (it is only disk; the archive is the source).
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

PIPELINE = Path(__file__).resolve().parents[1] / "pipeline"
sys.path.insert(0, str(PIPELINE))

import capture_bundle as bundle  # noqa: E402
import fullres_photo  # noqa: E402
import recipe as recipes  # noqa: E402


def recipe_params() -> dict:
    loaded = recipes.load_recipe(PIPELINE / "recipes" / "photo-fullres.yaml")
    (stage,) = loaded.stages
    return dict(stage.params)


def main() -> None:
    archive, work = Path(sys.argv[1]), Path(sys.argv[2])
    work.mkdir(parents=True, exist_ok=True)
    directory = work / "bundle"
    began = time.monotonic()
    capture = (
        bundle.read_bundle(directory) if directory.exists() else bundle.unpack(archive, directory)
    )
    unpack_s = time.monotonic() - began
    params = recipe_params()
    result: dict = {"archive": str(archive), "archiveBytes": archive.stat().st_size}
    for name, overrides in (("fast", {}), ("live", {"max_edge": 640, "jpeg_quality": 88})):
        out = work / name
        out.mkdir(exist_ok=True)
        for stale in out.iterdir():
            stale.unlink()
        settings = fullres_photo.Settings.from_params({**params, **overrides})
        began = time.monotonic()
        stats = fullres_photo.build(
            capture, out, settings, lambda line: print(line, file=sys.stderr)
        )
        result[name] = {
            "settings": {"max_edge": settings.max_edge, "jpeg_quality": settings.jpeg_quality},
            "wallS": round(time.monotonic() - began, 2),
            "stats": stats,
        }
    result["unpackS"] = round(unpack_s, 2)
    (work / "build.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({k: result[k]["wallS"] for k in ("fast", "live")}))


if __name__ == "__main__":
    main()
