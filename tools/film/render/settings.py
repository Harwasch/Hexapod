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
    # Look-dev stills of the drone lifting off the robot's dock (drone/camera.py); not film crops.
    "drone_wide": {"camera": "cam_drone_wide", "resolution": (1920, 1080)},
    "drone_tall": {"camera": "cam_drone_tall", "resolution": (1080, 1920)},
    # Look-dev close-up of the robot mid-pull (scene.py hero_cameras); not film crops.
    "hero_wide": {"camera": "cam_hero_wide", "resolution": (1920, 1080)},
    "hero_tall": {"camera": "cam_hero_tall", "resolution": (1080, 1920)},
}
# The crops the film itself is rendered in (the timeline has a camera per frame for each).
FILM_CROPS = ("wide", "tall")

# Stand-alone stills, each from its own .blend (tools/film/blender/urban): crops of their own, kept
# out of CROPS so the film's per-frame tables (scene.py's shutter, the frame planner) never see them.
STILL_CROPS: dict[str, dict[str, Any]] = {
    "urban_wide": {"camera": "cam_urban_wide", "resolution": (1920, 1080)},
    "urban_tall": {"camera": "cam_urban_tall", "resolution": (1080, 1920)},
    # The Hub deployed at a ranch base camp (tools/film/blender/basecamp).
    "basecamp_wide": {"camera": "cam_basecamp_wide", "resolution": (1920, 1080)},
    "basecamp_tall": {"camera": "cam_basecamp_tall", "resolution": (1080, 1920)},
}

# Each scene's .blend (in ~/.cache/hex-film/blend) and the crops it can render.
SCENES: dict[str, dict[str, Any]] = {
    "hillside": {"blend": "hillside.blend", "crops": tuple(CROPS)},
    "urban": {"blend": "urban.blend", "crops": ("urban_wide", "urban_tall")},
    "basecamp": {"blend": "basecamp.blend", "crops": ("basecamp_wide", "basecamp_tall")},
}


def crop_spec(crop: str) -> dict[str, Any]:
    """Camera and resolution of a film crop or a still's crop."""
    if crop in CROPS:
        return CROPS[crop]
    if crop in STILL_CROPS:
        return STILL_CROPS[crop]
    raise KeyError(
        f"unknown crop {crop!r}; expected one of {sorted(CROPS) + sorted(STILL_CROPS)}"
    )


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

# Per-frame shutter, by image motion (shutter.py measures it: the median ground displacement per
# frame, in frame heights). In the chapters listed the shutter shortens so the ground streaks at
# most `streak` frame heights (4 px at 1080p) during the exposure, never below `min` (43 degrees);
# everywhere else it stays at the 180-degree default. scene.py stores the table in the .blend.
SHUTTER: dict[str, Any] = {
    "chapters": ("overview",),
    "streak": 4 / 1080,
    "min": 0.12,
    "smooth_frames": 9,
}


def shutter_rule(motion: float, chapter: str) -> float:
    """Shutter (fraction of a frame) for a frame whose ground moves `motion` frame heights."""
    full = float(MOTION_BLUR["motion_blur_shutter"])
    if chapter not in SHUTTER["chapters"] or motion <= 0:
        return full
    return max(SHUTTER["min"], min(full, SHUTTER["streak"] / motion))


def shutter_at(scene: Any, crop: str, frame: int) -> float:
    """The .blend's stored shutter for `crop` at `frame`, or the default without a table."""
    table = scene.get("hex_film_shutter") if hasattr(scene, "get") else None
    full = float(MOTION_BLUR["motion_blur_shutter"])
    if not table or crop not in table:
        return full
    values = list(table[crop])
    start = int(table.get("start", 0))
    k = frame - start
    return float(values[k]) if 0 <= k < len(values) else full


# Cycles GPU backend. OptiX uses the RT cores; CUDA is only a diagnosis fallback (blender_job.py).
DEVICE = "OPTIX"


def apply(
    scene: Any, crop: str, samples: int | None = None, frame: int | None = None
) -> None:
    """Set `scene` up for a final render of `crop` (camera, resolution, Cycles, colour, blur).

    With `frame`, the shutter is that frame's from the .blend's table (shutter_at).
    """
    spec = crop_spec(crop)
    r = scene.render
    r.engine = "CYCLES"
    r.resolution_x, r.resolution_y = spec["resolution"]
    r.resolution_percentage = 100
    r.fps, r.fps_base = FPS, 1.0
    r.film_transparent = False
    r.use_persistent_data = False
    for key, value in MOTION_BLUR.items():
        setattr(r, key, value)
    if frame is not None:
        r.motion_blur_shutter = shutter_at(scene, crop, frame)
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
