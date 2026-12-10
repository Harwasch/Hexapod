"""The film's render settings: the one place they live (tools/film/README.md, Contract).

Pure data plus `apply()`, which takes a bpy scene, so this file imports without Blender
(the planner and its tests read CROPS and FPS) and inside Blender (blender_job.py applies it).
"""

from __future__ import annotations

from typing import Any

FPS = 24

# Each crop renders through its own camera at its own resolution (README, Contract).
CROPS: dict[str, dict[str, Any]] = {
    "wide": {"camera": "cam_wide", "resolution": (1920, 1080)},
    "tall": {"camera": "cam_tall", "resolution": (1080, 1920)},
}

# Final quality. Adaptive sampling stops early in flat sky; OIDN (on the GPU) cleans the rest.
CYCLES: dict[str, Any] = {
    "samples": 256,
    "use_adaptive_sampling": True,
    "adaptive_threshold": 0.02,
    "adaptive_min_samples": 32,
    "use_denoising": True,
    "denoiser": "OPENIMAGEDENOISE",
    "denoising_input_passes": "RGB_ALBEDO_NORMAL",
    "denoising_prefilter": "ACCURATE",
    "denoising_use_gpu": True,
    "max_bounces": 8,
    "diffuse_bounces": 3,
    "glossy_bounces": 3,
    "transmission_bounces": 6,
    "volume_bounces": 0,
    # Grass and leaf cards are alpha-cut; too few transparent bounces turns them black.
    "transparent_max_bounces": 16,
    "caustics_reflective": False,
    "caustics_refractive": False,
    "blur_glossy": 1.0,
    "sample_clamp_indirect": 10.0,
    "use_light_tree": True,
}

# AgX with its base look ("None" is AgX's own base contrast in Blender 4.2).
VIEW: dict[str, Any] = {
    "view_transform": "AgX",
    "look": "AgX - Medium High Contrast",
    "exposure": 0.0,
    "gamma": 1.0,
}

# 180-degree shutter at 24 fps, centred on the frame.
MOTION_BLUR: dict[str, Any] = {
    "use_motion_blur": True,
    "motion_blur_shutter": 0.5,
    "motion_blur_position": "CENTER",
}

# Cycles GPU backend. OptiX uses the RT cores; CUDA is only a diagnosis fallback (blender_job.py).
DEVICE = "OPTIX"


def apply(scene: Any, crop: str, samples: int | None = None) -> None:
    """Set `scene` up for a final render of `crop` (camera, resolution, Cycles, colour, blur)."""
    spec = CROPS[crop]
    r = scene.render
    r.engine = "CYCLES"
    r.resolution_x, r.resolution_y = spec["resolution"]
    r.resolution_percentage = 100
    r.fps, r.fps_base = FPS, 1.0
    r.film_transparent = False
    r.use_persistent_data = False
    for key, value in MOTION_BLUR.items():
        setattr(r, key, value)
    for key, value in CYCLES.items():
        setattr(scene.cycles, key, value)
    if samples is not None:
        scene.cycles.samples = samples
        scene.cycles.adaptive_min_samples = min(
            scene.cycles.adaptive_min_samples, samples
        )
    scene.cycles.device = "GPU"
    scene.display_settings.display_device = "sRGB"
    for key, value in VIEW.items():
        setattr(scene.view_settings, key, value)
    scene.sequencer_colorspace_settings.name = "sRGB"
