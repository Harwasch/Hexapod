"""Local look-check render of the urban still on the CPU (the final goes through render/cli.py).

    heavy blender -b ~/.cache/hex-film/blend/urban.blend -P tools/film/blender/urban/qa_render.py -- \
        --crop urban_wide --samples 48 --percent 50 --out qa/urban_wide.png

The film's settings (render/settings.py), only the samples, size and device changed.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "render"))
import settings


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    p = argparse.ArgumentParser(prog="qa_render.py")
    p.add_argument("--crop", default="urban_wide", choices=sorted(settings.STILL_CROPS))
    p.add_argument("--samples", type=int, default=48)
    p.add_argument("--percent", type=int, default=50)
    p.add_argument("--threads", type=int, default=6)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args(argv)
    scene = bpy.context.scene
    settings.apply(scene, a.crop, a.samples, frame=scene.frame_current)
    scene.camera = bpy.data.objects[settings.crop_spec(a.crop)["camera"]]
    scene.render.resolution_percentage = a.percent
    scene.render.use_motion_blur = False
    scene.cycles.device = "CPU"
    scene.cycles.denoising_use_gpu = False
    scene.render.threads_mode = "FIXED"
    scene.render.threads = a.threads
    fmt = scene.render.image_settings
    fmt.file_format, fmt.color_mode, fmt.color_depth = "PNG", "RGB", "8"
    a.out.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    bpy.ops.render.render(write_still=False)
    bpy.data.images["Render Result"].save_render(str(a.out), scene=scene)
    print(
        f"[qa] {a.crop} {a.samples} spp {a.percent}% in {time.monotonic() - t0:.0f} s -> {a.out}"
    )


main()
