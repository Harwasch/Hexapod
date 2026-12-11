"""The infestation's inputs from the film's own data: world.json, the timeline and the ranch layout.

Pure numpy (no bpy): broom.py turns the result into instances, and tests/plots can call it too.
"""

from __future__ import annotations

import math

import numpy as np

from . import infestation, proplayout
from .data import Timeline, World

LOW_AGL = 6.0
ROBOT_CHAPTERS = (
    "descent",
    "chase",
)  # cameras below this (m above ground) get a clear sight line to the robot


def low_cameras(world: World, tl: Timeline, step: int = 2) -> list:
    out = []
    for f in tl.frames[::step]:
        for crop, aspect in (("wide", 16 / 9), ("tall", 9 / 16)):
            c = f[crop]
            pos = np.asarray(c["pos"], dtype=np.float64)
            agl = pos[2] - float(world.terrain.sample(pos[0], pos[1]))
            if agl > LOW_AGL:
                continue
            vfov = math.radians(c.get("fov", 40.0))
            half = math.atan(math.tan(vfov / 2) * aspect)
            look = np.asarray(c["look"], dtype=np.float64)
            if f.get("chapter") not in ROBOT_CHAPTERS:
                # The low start of the overview looks across the hillside, not at the robot:
                # keep its lens clear, but let the stand it looks over stand.
                look = pos + 4.0 * (look - pos) / max(np.linalg.norm(look - pos), 1e-6)
            out.append((pos, look, half))
    return out


def context(
    world: World, tl: Timeline, lay: proplayout.Layout | None = None
) -> tuple[infestation.Context, proplayout.Layout]:
    oaks = np.array([o["pos"][:2] for o in world.oaks]) if world.oaks else None
    if lay is None:
        lay = proplayout.layout(world.terrain.sample, world.swath, oaks)
    keep_out = []
    if lay.trough:
        keep_out.append((*lay.trough["pos"], 5.0))
    if lay.pickup:
        keep_out.append((*lay.pickup["pos"], 4.0))
    if lay.gate:
        keep_out.append((*lay.gate["pos"], 3.5))
    for q in lay.corner_posts:
        keep_out.append((float(q[0]), float(q[1]), 0.5))
    targets = (
        np.array([b["pos"][:2] for b in world.broom])
        if world.broom
        else np.zeros((0, 2))
    )
    sw = world.swath
    cx, cy = 0.5 * (sw["x0"] + sw["x1"]), 0.5 * (sw["y0"] + sw["y1"])
    ctx = infestation.Context(
        height=world.terrain.sample,
        swath=sw,
        rows=list(world.rows),
        targets=targets,
        road=lay.road,
        fences=list(lay.fences),
        keep_out=keep_out,
        oaks=np.zeros((0, 2)) if oaks is None else oaks,
        cameras=low_cameras(world, tl),
        # Round the work and down the slope the descent flies over (to the road's south end).
        region=(cx - 260, cx + 230, cy - 430, cy + 230),
        # Old stands on the swath's west and south edges: behind the robot as the chase starts,
        # and across the foreground as the overview pulls back.
        anchors=np.array(
            [
                [sw["x0"] - 11, sw["y0"] + 6],
                [sw["x0"] - 9, sw["y0"] + 34],
                [sw["x0"] + 12, sw["y0"] - 16],
                [sw["x0"] + 38, sw["y0"] - 9],
                [sw["x0"] - 18, sw["y0"] - 22],
            ]
        ),
    )
    return ctx, lay


def forb_area(world: World) -> tuple[np.ndarray, float]:
    """Forbs near the work only: round the chase corner and the swath's lower half."""
    sw = world.swath
    return np.array([sw["x0"] + 25.0, sw["y0"] + 10.0]), 75.0
