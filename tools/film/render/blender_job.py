"""Render one frame inside Blender: apply settings.py, pick the GPU, write 16-bit and 8-bit PNGs.

    blender -b scene.blend --python-exit-code 1 -P blender_job.py -- '<job json>'

Job keys: crop, frame, out16, out8, samples (null = final), device (OPTIX, CUDA or CPU).
Prints one `HEXFILM_RESULT {json}` line with the timings and the device that rendered.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
import settings


def use_device(kind: str) -> list[str]:
    """Enable every device of `kind`; fail rather than fall back to the CPU silently."""
    if kind == "CPU":
        bpy.context.scene.cycles.device = "CPU"
        return ["CPU"]
    prefs = bpy.context.preferences.addons["cycles"].preferences
    prefs.compute_device_type = kind
    prefs.get_devices()
    names = []
    for d in prefs.devices:
        d.use = d.type == kind
        if d.use:
            names.append(d.name)
    if not names:
        raise SystemExit(
            f"no {kind} device: {[(d.type, d.name) for d in prefs.devices]}"
        )
    return names


def main() -> None:
    job = json.loads(sys.argv[sys.argv.index("--") + 1])
    scene = bpy.context.scene
    settings.apply(scene, job["crop"], job.get("samples"), frame=int(job["frame"]))
    camera = settings.crop_spec(job["crop"])["camera"]
    if camera not in bpy.data.objects:
        raise SystemExit(f"camera {camera} not in the scene")
    scene.camera = bpy.data.objects[camera]
    devices = use_device(job.get("device", settings.DEVICE))
    scene.frame_set(int(job["frame"]))

    t0 = time.monotonic()
    bpy.ops.render.render(write_still=False)
    render_s = time.monotonic() - t0

    image = bpy.data.images["Render Result"]
    fmt = scene.render.image_settings
    fmt.file_format, fmt.color_mode, fmt.compression = "PNG", "RGB", 15
    for depth, key in (("16", "out16"), ("8", "out8")):
        fmt.color_depth = depth
        Path(job[key]).parent.mkdir(parents=True, exist_ok=True)
        image.save_render(job[key], scene=scene)
    result = {
        "render_s": round(render_s, 2),
        "devices": devices,
        "samples": scene.cycles.samples,
    }
    print("HEXFILM_RESULT " + json.dumps(result), flush=True)


main()
