"""Look-dev and measurement renders of the saved hillside.blend on the CPU.

    heavy blender -b ~/.cache/hex-film/blend/hillside.blend --python tools/film/blender/world/lookdev.py -- \
        --out DIR [--shots chase,aerial] [--crops wide,tall] [--scale 0.3333] [--samples 24] [--threads 6]

Writes DIR/<shot>_<crop>.png and DIR/<shot>_<crop>.json (render seconds, samples, memory peak, size).
Shots are frames of the film's timeline (see SHOTS).
"""

from __future__ import annotations

import argparse
import json
import resource
import sys
import time
from pathlib import Path

import bpy

SHOTS = {
    "opening": 0,  # the held opening frame: 84 m up, 350 m out, sun from the left
    "chase": 170,  # 3 m behind the robot, low, looking toward the sun, mid-pull
    "overview": 390,  # pulling back over the swath, about 40 m up
    "aerial": 504,  # the overview's last frame: 150 m up over the whole swath
    "horizon": 360,  # the pull-back, camera level: the far ridges and the haze
}


def parse() -> argparse.Namespace:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--shots", default="opening,chase,overview")
    p.add_argument("--crops", default="wide")
    p.add_argument("--scale", type=float, default=1 / 3)
    p.add_argument("--samples", type=int, default=24)
    p.add_argument("--threads", type=int, default=6)
    p.add_argument("--no-blur", action="store_true")
    p.add_argument("--no-denoise", action="store_true")
    return p.parse_args(argv)


def main() -> None:
    a = parse()
    a.out.mkdir(parents=True, exist_ok=True)
    scene = bpy.context.scene
    c = scene.cycles
    scene.render.engine = "CYCLES"
    c.device = "CPU"
    c.samples = a.samples
    c.use_adaptive_sampling = False
    c.use_denoising = not a.no_denoise
    c.denoiser = "OPENIMAGEDENOISE"
    c.denoising_input_passes = "RGB_ALBEDO_NORMAL"
    c.max_bounces = 8
    c.diffuse_bounces = 3
    c.glossy_bounces = 3
    c.transmission_bounces = 6
    c.volume_bounces = 0
    c.sample_clamp_indirect = 10.0
    scene.render.threads_mode = "FIXED"
    scene.render.threads = a.threads
    scene.render.use_motion_blur = not a.no_blur
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_depth = "8"
    for crop in a.crops.split(","):
        w, h = (1920, 1080) if crop == "wide" else (1080, 1920)
        scene.camera = bpy.data.objects[f"cam_{crop}"]
        scene.render.resolution_x = round(w * a.scale)
        scene.render.resolution_y = round(h * a.scale)
        scene.render.resolution_percentage = 100
        for shot in a.shots.split(","):
            frame = SHOTS[shot] if shot in SHOTS else int(shot)
            scene.frame_set(frame)
            path = a.out / f"{shot}_{crop}.png"
            scene.render.filepath = str(path)
            t0 = time.time()
            bpy.ops.render.render(write_still=True)
            dt = time.time() - t0
            peak_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
            info = {
                "shot": shot,
                "frame": frame,
                "crop": crop,
                "resolution": [scene.render.resolution_x, scene.render.resolution_y],
                "samples": a.samples,
                "threads": a.threads,
                "seconds": round(dt, 1),
                "process_peak_rss_mb": round(peak_mb),
                "motion_blur": scene.render.use_motion_blur,
            }
            (a.out / f"{shot}_{crop}.json").write_text(json.dumps(info, indent=1))
            print("[lookdev]", json.dumps(info))


if __name__ == "__main__":
    main()
