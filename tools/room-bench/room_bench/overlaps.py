"""Minimum-norm contact correction with a measured-depth veto."""

import numpy as np
from agent.geometry import Frame
from agent.rendering import render
from scipy.optimize import LinearConstraint, minimize

from .batch import renderer
from .dynamics import F, Hit, World, pairs
from .fit import MIN_MATCHES, observe, scatter_mm
from .model import Model, Row, move_node, surface

MAX_SHIFT = 0.05


def separation(normals: F, hits: list[Hit]) -> F:
    """Shortest translation satisfying all the contact planes."""
    constraint = LinearConstraint(normals, [h.depth for h in hits], np.inf)
    result = minimize(
        lambda x: 0.5 * (x @ x),
        np.zeros(normals.shape[1]),
        jac=lambda x: x,
        method="SLSQP",
        constraints=constraint,
    )
    if not result.success or not np.isfinite(result.x).all():
        raise ValueError("no consistent separating translation")
    solution: F = result.x
    return solution


def shifts(hits: list[Hit], movable: list[str]) -> dict[str, F]:
    """Resolve all current separating planes jointly, keeping fixed bodies locked."""
    names = sorted({n for h in hits for n in (h.a, h.b) if n in movable})
    normals = np.zeros((len(hits), len(names), 3))
    for i, h in enumerate(hits):
        if round(h.depth, 6) > MAX_SHIFT:
            raise ValueError(f"{h.a}/{h.b} overlap exceeds 5 cm")
        if h.a not in names and h.b not in names:
            raise ValueError("cannot move a fixed pair")
        if h.a in names:
            normals[i, names.index(h.a)] = -h.normal
        if h.b in names:
            normals[i, names.index(h.b)] = h.normal
    solution = separation(normals.reshape(len(hits), -1), hits)
    motion: dict[str, F] = {}
    for name, t in zip(names, solution.reshape(-1, 3), strict=True):
        length = float(np.linalg.norm(t))
        if round(length, 6) > MAX_SHIFT:
            raise ValueError(f"{name} would move more than 5 cm")
        if length > 1e-8:
            motion[name] = t * min(1.0, MAX_SHIFT / length)
    return motion


def check_depth(before: Model, after: Model, name: str, change: F, cameras: list[Frame]) -> Row:
    """Compare identical visible depth rays sensitive to this translation.

    Unchanged faces (e.g. a vertical face sliding up a wall) would dilute
    the median. Estimate scatter within each frame to exclude camera bias.
    """
    others = [surface(before.meshes[r["name"]]) for r in before.rows if r["name"] != name]
    original = before.meshes[name]
    min_change_mm = 0.5 * 1000 * np.linalg.norm(change)
    samples = []
    deviations = []
    with renderer(others) as draw:
        views = [observe(c, draw, original, 2 * MAX_SHIFT) for c in cameras]
    for camera, view in zip(cameras, views, strict=True):
        old, new = [render([surface(m.meshes[name])], view.camera)[1] for m in (before, after)]
        valid = view.eligible & (old > 0) & (new > 0) & (abs(old - new) > min_change_mm)
        if valid.any():
            errors = np.stack((old[valid], new[valid])).astype(float) - camera.depth[valid]
            samples.append(errors)
            deviations.append(errors - np.median(errors, axis=1, keepdims=True))
    if not samples or sum(s.shape[1] for s in samples) < MIN_MATCHES:
        raise ValueError(f"insufficient visible depth for {name} along correction")
    a, b = np.median(abs(np.hstack(samples)), axis=1)
    noise = min(scatter_mm(residuals) for residuals in np.hstack(deviations))
    if b > a + noise:
        raise ValueError(f"{name} depth degrades {a:.2f} -> {b:.2f} mm beyond noise {noise:.2f} mm")
    return {"shiftM": change.tolist(), "beforeMm": float(a), "afterMm": float(b), "noiseMm": noise}


def overlaps(data: bytes, cameras: list[Frame], *, fix: bool = False) -> tuple[bytes, Row]:
    world = World(data, cameras, probe=True)
    hits = world.hits()
    report: Row = {"pairs": pairs(hits), "moves": {}}
    if not fix or not hits:
        return data, report
    motion = shifts(hits, world.movable)
    before = world.model
    del world  # Release the original shell BVH before compiling the correction.
    for name, change in motion.items():
        transform = np.eye(4)
        transform[:3, 3] = change
        data = move_node(data, name, transform)
    corrected = World(data, cameras, probe=True)
    if corrected.hits():
        raise ValueError("correction leaves or creates overlaps")
    after = corrected.model
    del corrected
    for name, change in motion.items():
        report["moves"][name] = check_depth(before, after, name, change, cameras)
    return data, report
