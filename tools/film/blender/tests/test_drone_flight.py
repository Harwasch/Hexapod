"""The drone's planned flight: on the dock exactly at both ends, smooth and drone-like between."""

from __future__ import annotations

import importlib.util
import math
import sys
from pathlib import Path

import numpy as np
import pytest

# drone/__init__.py imports bpy; spec.py and flight.py are pure numpy, so load them on their own.
_DRONE = Path(__file__).resolve().parents[1] / "drone"


def _load(name: str):
    s = importlib.util.spec_from_file_location(name, _DRONE / f"{name}.py")
    assert s and s.loader
    m = importlib.util.module_from_spec(s)
    sys.modules[name] = m
    s.loader.exec_module(m)
    return m


spec = _load("spec")
flight = _load("flight")

FRAMES = np.arange(0, 530)
LAUNCH, LAND = 125, 520


def yaw_mat(a: float) -> np.ndarray:
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1.0]])


def dock_track(walk: bool):
    """A dock that stands, or walks +x at 0.3 m/s turning slowly, and pitches a little."""
    t = FRAMES / 24.0
    pos = np.zeros((len(FRAMES), 3))
    pos[:, 2] = 10.3
    yaw = np.zeros(len(FRAMES))
    if walk:
        pos[:, 0] = 0.3 * t
        pos[:, 2] += 0.01 * np.sin(4 * t)
        yaw = 0.05 * t
    rot = np.stack([yaw_mat(a) for a in yaw])
    return pos, rot


def plan(walk: bool):
    pos, rot = dock_track(walk)
    path = flight.teardrop(pos[LAUNCH], math.radians(45))
    return pos, rot, flight.plan(FRAMES, pos, rot, LAUNCH, LAND, path)


@pytest.mark.parametrize("walk", [False, True])
def test_on_the_dock_at_both_ends(walk):
    pos, rot, fl = plan(walk)
    lift = fl.at(fl.marks["lift"])
    land = fl.at(LAND)
    for i in [*range(lift + 1), *range(land, len(FRAMES))]:
        assert np.allclose(fl.pos[i], pos[i], atol=1e-9), i
        assert np.allclose(flight.quat_to_mat(fl.quat[i]), rot[i], atol=1e-6), i
    assert np.all(fl.rpm[: fl.at(LAUNCH)] == 0)
    assert fl.rpm[fl.at(fl.marks["lift"])] > spec.RPM_HOVER


@pytest.mark.parametrize("walk", [False, True])
def test_smooth_drone_like_motion(walk):
    _, _, fl = plan(walk)
    dt = 1 / 24
    air = slice(fl.at(fl.marks["lift"]) + 1, fl.at(LAND) - 1)
    vel = np.diff(fl.pos, axis=0) / dt
    acc = np.diff(vel, axis=0) / dt
    assert np.linalg.norm(acc[air], axis=1).max() < spec.MAX_ACCEL * 1.3
    assert np.linalg.norm(vel[air], axis=1).max() < 15.0
    # Banked, never past the limit.
    R = flight.quat_to_mat(fl.quat)
    tilt = np.degrees(np.arccos(np.clip(R[:, 2, 2], -1, 1)))
    assert tilt.max() <= math.degrees(spec.MAX_TILT) + 3.0
    assert tilt[air].max() > 5.0  # it does bank into the loop
    # No snapping: rotation changes less than 8 degrees a frame.
    d = np.abs(np.sum(fl.quat[1:] * fl.quat[:-1], axis=1))
    assert np.degrees(2 * np.arccos(np.clip(d, -1, 1))).max() < 8.0
    # It climbs to the path and comes back down onto the pad.
    assert fl.above_dock.max() > 10.0
    assert fl.above_dock[fl.at(LAND) - 1] < 0.05


def test_too_short_sortie_is_refused():
    pos, rot = dock_track(False)
    with pytest.raises(ValueError):
        flight.plan(FRAMES, pos, rot, 200, 300, [(0, 0, 20)])


def test_spline_is_clamped_and_through_knots():
    tk = np.array([0.0, 1.0, 3.0, 4.0])
    yk = np.array([[0.0], [2.0], [-1.0], [5.0]])
    t = np.linspace(0, 4, 401)
    y = flight.clamped_spline(tk, yk, t)
    assert np.allclose(y[[0, 100, 300, 400], 0], yk[:, 0])
    eps = 1e-6
    ends = flight.clamped_spline(tk, yk, np.array([0.0, eps, 4.0 - eps, 4.0]))[:, 0]
    assert abs(ends[1] - ends[0]) / eps < 1e-3 and abs(ends[3] - ends[2]) / eps < 1e-3
