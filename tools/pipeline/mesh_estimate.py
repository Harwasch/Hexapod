"""What a photo-mesh run costs, before it runs: the automatic build and Make it better.

Price = the providers table (`providers.py`, Modal list prices) x stage seconds. The L4
seconds were timed on two real scans on 2026-12-27 (`infra/modal/mesh_bench.py`, 8 threads):
80 photos took 650 s and 315 photos 2,437 s. Every estimate stays a range [lo, hi].

Assumptions (OpenMVS 2.3 on Modal's L4 function, which reserves
2 cores + 48 GiB and may burst to 8 cores, `infra/modal/app.py` `run_stage_mesh_l4`):

- frames kept: 1.5-3.0 per scan second after the 5 cm / 5 deg motion gate, capped by the
  option's `max_frames`, never fewer than 40;
- pose (Modal cpu4): SIFT at 1600 px + sequential matching (overlap 10) + triangulation
  and the ARKit-refine bundle adjustment: 1.4-2.9 s a frame, plus 60-180 s fixed;
- on the L4, per frame at depth resolution level 1: undistort 0.05-0.15 s,
  DensifyPointCloud with the LiDAR fill 1.2-2.3 s, ReconstructMesh 2.6-8.2 s (0.55 of
  that with points 4 px apart, as the automatic build has them), TextureMesh
  (4096 pages) 0.8-2.4 s, and RefineMesh, which only a focus build runs, 1.6-2.9 s.
  Not timed: level 0 has 4x the pixels: densify x3.5, reconstruct x2.5, refine x3.0;
  8192 pages: texture x1.4;
- a focus build takes the finished build's photos and cameras and builds only the area
  (`focus_region.py`): 538 s where the whole scan took 2,111 s, and no pose stage. The low
  end is that; the high end is a scan whose finished build has no files left to start from;
- fixed L4 time: container start and frame transfer 120-360 s, the coarse lod's
  second TextureMesh 40-120 s, gltfpack 30-120 s;
- normalize (ffmpeg on the worker) and publishing run on the always-on Fly worker and
  add no per-run charge.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any

from modal_adapter import reservation_rate
from providers import MODAL_CORE_HOUR_USD, provider

Range = tuple[float, float]

KEPT_PER_SECOND: Range = (1.5, 3.0)
MIN_FRAMES = 40
POSE_PER_FRAME: Range = (1.4, 2.9)
POSE_FIXED: Range = (60.0, 180.0)
L4_PER_FRAME: dict[str, Range] = {
    "undistort": (0.05, 0.15),
    "densify": (1.2, 2.3),
    "reconstruct": (2.6, 8.2),
    "refine": (1.6, 2.9),
    "texture": (0.8, 2.4),
}
FULL_RESOLUTION = {"densify": 3.5, "reconstruct": 2.5, "refine": 3.0}
TEXTURE_8K = 1.4
SPACED = 0.55
#: The finer model's own steps and the detail blocks, which a focus build leaves out: 14
#: minutes more on the L4 and 3.5 on cpu4 for a scan of 282 photos (2027-01-02).
FINER_L4: Range = (2.0, 4.0)
FINER_POSE: Range = (0.5, 1.0)
REUSED_FOCUS = 0.25
L4_FIXED: Range = (190.0, 600.0)
#: The quick build before the full one: 186 s for 81 photos, 101 of them painting.
QUICK_FIXED: Range = (60.0, 150.0)
QUICK_PER_FRAME: Range = (0.4, 1.3)
#: The mesh function may use 8 cores while reserving 2; Modal bills the larger.
BURST_CORES = 6.0


@dataclass(frozen=True)
class Option:
    id: str
    label: str
    overrides: dict[str, dict[str, Any]]
    needs_focus: bool = False
    #: Shown to people. The others stay runnable, for jobs already queued and the bench.
    offered: bool = True


#: The automatic build is the recipe's own parameters; each option overrides them.
#: On a real scan (2026-12-27, held-out photos, same cameras) Focus area scored 25.0 dB
#: where the automatic build scored 23.1. More detail and Sharper texture gained nothing
#: and More detail broke thin objects, so they are not offered.
AUTO = Option("auto", "Automatic", {})
OPTIONS: tuple[Option, ...] = (
    Option(
        "detail",
        "More detail",
        {
            "normalize": {"max_frames": 500},
            "mesh": {
                "densify_resolution_level": 0,
                "surface_triangles": 1_500_000,
                "point_spacing": None,
                "fine_triangles": 1_500_000,
            },
        },
        offered=False,
    ),
    Option(
        "texture",
        "Sharper texture",
        {
            "normalize": {"max_frames": 450},
            "mesh": {"max_texture_size": 8192, "fine_texture": None},
        },
        offered=False,
    ),
    Option(
        "area",
        "Focus area",
        {
            "normalize": {"max_frames": 300},
            # The focus is cropped out of the whole surface, so that is built uncapped.
            "mesh": {
                "densify_resolution_level": 0,
                "surface_triangles": 0,
                "point_spacing": None,
                "refine": True,
                "refine_resolution_level": 0,
                "max_texture_size": 8192,
                "fine_texture": None,
                "focus_lod": 2,
                # Measured on whole scans only.
                "more_partners": False,
                "even_paint": False,
            },
        },
        needs_focus=True,
    ),
)
BY_ID = {option.id: option for option in OPTIONS}

#: The recipe's own values the estimate reads (kept equal to recipes/photo-mesh.yaml;
#: `tests/test_mesh_estimate.py` checks it).
RECIPE_DEFAULTS: dict[str, dict[str, Any]] = {
    "normalize": {"max_frames": 350},
    "mesh": {
        "densify_resolution_level": 1,
        "point_spacing": 4,
        "refine": False,
        "refine_resolution_level": 1,
        "max_texture_size": 4096,
    },
}


def params(option: str, focus: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """The job's stage overrides for `option`; `focus` in the capture frame."""
    chosen = BY_ID[option]
    if chosen.needs_focus != (focus is not None):
        raise ValueError(f"{chosen.label} {'needs' if chosen.needs_focus else 'takes no'} focus")
    overrides = copy.deepcopy(chosen.overrides)
    # The place already shows the scan's model: no first look to rush out.
    overrides["quick"] = {"enabled": False}
    if focus is not None:
        overrides.setdefault("normalize", {})["focus"] = focus
        overrides.setdefault("mesh", {})["focus"] = focus
    return overrides


def _merged(option: Option) -> dict[str, dict[str, Any]]:
    merged = copy.deepcopy(RECIPE_DEFAULTS)
    for stage, values in option.overrides.items():
        merged.setdefault(stage, {}).update(values)
    return merged


def _rates() -> tuple[Range, float]:
    modal = provider("modal")
    if modal is None:
        raise LookupError("no Modal prices")
    l4, cpu4 = modal.rate("l4"), modal.rate("cpu4")
    reserved = reservation_rate("l4")
    if l4 is None or cpu4 is None or reserved is None:
        raise LookupError("Modal L4 or cpu4 is unpriced")
    low = l4.usd_per_hour + reserved.usd_per_hour
    return (low, low + BURST_CORES * MODAL_CORE_HOUR_USD), cpu4.usd_per_hour


@dataclass(frozen=True)
class Estimate:
    usd: Range
    minutes: float
    frames: tuple[int, int]


def estimate(option: str, scan_seconds: float) -> Estimate:
    """USD range and expected minutes for one run of `option` ("auto" or an option id)."""
    chosen = AUTO if option == "auto" else BY_ID[option]
    merged = _merged(chosen)
    cap = int(merged["normalize"]["max_frames"])
    frames = tuple(
        max(MIN_FRAMES, min(cap, round(scan_seconds * rate))) for rate in KEPT_PER_SECOND
    )
    mesh = merged["mesh"]
    scale = {stage: 1.0 for stage in L4_PER_FRAME}
    if mesh["densify_resolution_level"] == 0:
        scale["densify"] = FULL_RESOLUTION["densify"]
        scale["reconstruct"] = FULL_RESOLUTION["reconstruct"]
    if mesh["point_spacing"]:
        scale["reconstruct"] *= SPACED
    if not mesh["refine"]:
        scale["refine"] = 0.0
    elif mesh["refine_resolution_level"] == 0:
        scale["refine"] = FULL_RESOLUTION["refine"]
    if int(mesh["max_texture_size"]) >= 8192:
        scale["texture"] = TEXTURE_8K
    (l4_low, l4_high), cpu4 = _rates()
    seconds = []
    for bound, count in enumerate(frames):
        pose = POSE_FIXED[bound] + POSE_PER_FRAME[bound] * count
        gpu = L4_FIXED[bound] + sum(
            per[bound] * scale[stage] * count for stage, per in L4_PER_FRAME.items()
        )
        if not chosen.needs_focus:
            pose += FINER_POSE[bound] * count
            gpu += FINER_L4[bound] * count
        if chosen is AUTO:
            gpu += QUICK_FIXED[bound] + QUICK_PER_FRAME[bound] * count
        if chosen.needs_focus and bound == 0:
            pose, gpu = 0.0, REUSED_FOCUS * gpu
        seconds.append((pose, gpu))
    usd = (
        seconds[0][0] / 3600 * cpu4 + seconds[0][1] / 3600 * l4_low,
        seconds[1][0] / 3600 * cpu4 + seconds[1][1] / 3600 * l4_high,
    )
    middle = sum(pose + gpu for pose, gpu in seconds) / 2
    return Estimate(
        usd=(round(usd[0], 2), round(usd[1], 2)),
        minutes=round(middle / 60),
        frames=(int(frames[0]), int(frames[1])),
    )
