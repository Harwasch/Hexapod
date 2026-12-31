"""Three seconds of free motion under gravity. Keep the submitted poses for review."""

import mujoco as mj
import numpy as np
from agent.geometry import Frame

from .dynamics import World, colliders, pairs
from .model import Row


def supports(world: World) -> dict[str, list[str]]:
    """Net upward contact force at rest, including friction."""
    m, d = world.m, world.d
    loads: dict[tuple[str, str], float] = {}
    force = np.zeros(6)
    for i, c in enumerate(d.contact):
        a, b = (world.bodies[int(m.geom_bodyid[g])] for g in (c.geom1, c.geom2))
        mj.mj_contactForce(m, d, i, force)
        up = float(force[:3] @ c.frame.reshape(3, 3)[:, 2])
        for key, amount in (((b, a), up), ((a, b), -up)):
            loads[key] = loads.get(key, 0.0) + amount
    return {
        name: sorted(b for (a, b), load in loads.items() if a == name and load > 1e-5)
        for name in world.movable
    }


def physics(data: bytes, cameras: list[Frame]) -> tuple[bytes, Row]:
    world = World(data, cameras)
    if not world.movable:
        raise ValueError("no movable objects")
    m, d = world.m, world.d
    ids = [i for i, name in world.bodies.items() if name in world.movable]
    start = d.xipos[ids].copy()
    moved = np.zeros(len(ids))
    tipped = np.zeros(len(ids))
    steps = round(3 / m.opt.timestep)
    for step in range(steps + 1):
        # mj_step computes Cartesian positions before integrating the state.
        if step < steps:
            mj.mj_step(m, d)
        else:
            mj.mj_forward(m, d)
        # Peak COM displacement and tilt of the original vertical. Yaw is not tipping.
        moved = np.maximum(moved, np.linalg.norm(d.xipos[ids] - start, axis=1))
        tipped = np.maximum(tipped, np.rad2deg(np.arccos(np.clip(d.xmat[ids, 8], -1.0, 1.0))))
    if (
        any(w.number for w in d.warning)
        or not np.isfinite(d.qpos).all()
        or not np.isclose(d.time, 3)
    ):
        raise ValueError("unstable numerical integration")
    held = supports(world)
    remaining = pairs(world.hits())
    objects: dict[str, Row] = {}
    for i, dist, angle in zip(ids, moved, tipped, strict=True):
        name = world.bodies[i]
        objects[name] = {
            "movedMm": float(dist * 1000),
            "tippedDeg": float(angle),
            "stable": bool(dist < 0.01 and angle < 2),
            "supportedBy": held[name],
            "parts": len(world.solids[name]["parts"]),
            "overlaps": [p for p in remaining if name in (p["a"], p["b"])],
        }
    return colliders(data, world), {
        "seconds": steps * m.opt.timestep,
        "objects": objects,
        "overlaps": remaining,
    }
