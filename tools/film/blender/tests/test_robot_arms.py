"""The two arms' kinematics (pure Python): IK round trips and the two-arm pull's clearance."""

from __future__ import annotations

import importlib.util
import math
import sys
import types
from pathlib import Path

# robot/__init__.py imports bpy; spec.py and kinematics.py are pure, so load them on their own.
_DIR = Path(__file__).resolve().parents[1] / "robot"
_pkg = types.ModuleType("robot_pure")
_pkg.__path__ = [str(_DIR)]
sys.modules["robot_pure"] = _pkg


def _load(name: str):
    spec_ = importlib.util.spec_from_file_location(f"robot_pure.{name}", _DIR / f"{name}.py")
    assert spec_ and spec_.loader
    mod = importlib.util.module_from_spec(spec_)
    sys.modules[spec_.name] = mod
    spec_.loader.exec_module(mod)
    return mod


spec = _load("spec")
K = _load("kinematics")


def _tool(yaw: float, tilt: float) -> tuple[float, float, float]:
    a = -math.pi / 2 + tilt
    return (math.cos(a) * math.cos(yaw), math.cos(a) * math.sin(yaw), math.sin(a))


def _solve(k: int, p_body, tilt: float):
    t = spec.turret(k)
    off = spec.arm_off(k)
    loc = tuple(p_body[i] - t[i] for i in range(3))
    yaw = K.plane_yaw(loc[0], loc[1], off)
    a = K.arm_ik(loc, _tool(yaw, tilt), yaw, off)
    pts = [tuple(q[i] + t[i] for i in range(3)) for q in K.arm_points(a, off)]
    return a, pts, loc


def test_arms_mirror() -> None:
    assert spec.turret(0)[1] == -spec.turret(1)[1] > 0
    assert spec.arm_off(0) == -spec.arm_off(1)


def test_ik_round_trip_both_arms() -> None:
    # The last case is the release over the hopper: in reach only with the tool leaning
    # toward it (motion.BIN_TILT), which is why the carry tilts the tool.
    cases = [(p, t) for p in ((0.72, 0.05, -0.18), (0.6, -0.12, -0.1), (0.5, 0.3, 0.1))
             for t in (0.0, 0.4, -0.3)] + [((spec.BIN_X, 0.0, spec.BIN_TOP + 0.1), 0.75)]
    for k in range(2):
        for p, tilt in cases:
            a, pts, loc = _solve(k, p, tilt)
            fk = K.arm_fk(a, spec.arm_off(k))
            assert math.dist(fk, loc) < 1e-6, (k, p, tilt)
            assert math.dist(pts[-1], p) < 1e-6


def test_two_arm_pull_keeps_links_apart() -> None:
    """Either arm grips the base while the other clamps a stem on its own side of the crown:
    centre lines >= 7.5 cm apart through the lift for plants where the timeline puts them
    (0.6-0.8 m ahead, within 0.15 m of the centre line)."""
    worst = 9.0
    for x in (0.6, 0.66, 0.72, 0.8):
        for y in (-0.15, -0.1, -0.05, 0.0, 0.05, 0.1, 0.15):
            for z in (-0.13, -0.22):
                for pull, lift in ((p, h) for p in (0, 1) for h in (0.0, 0.1, 0.2, 0.3)):
                    sy = spec.SIDES[1 - pull] * spec.STEADY_SPREAD
                    base = (x, y, z + spec.GRASP_HEIGHT + lift)
                    top = (x, y + sy, z + spec.STEADY_HEIGHT + lift)
                    _, pp, _ = _solve(pull, base, spec.PULL_TILT)
                    _, ps, _ = _solve(1 - pull, top, spec.STEADY_TILT)
                    for i in range(3):
                        for j in range(3):
                            worst = min(worst, K.seg_dist(pp[i], pp[i + 1], ps[j], ps[j + 1]))
    assert worst >= 0.075, worst


def test_seg_dist() -> None:
    assert math.isclose(K.seg_dist((0, 0, 0), (1, 0, 0), (0.5, 1, 0), (0.5, 2, 0)), 1.0)
    assert math.isclose(K.seg_dist((0, 0, 0), (1, 0, 0), (2, 0, 1), (3, 0, 1)), math.sqrt(2))
    assert K.seg_dist((0, 0, 0), (1, 1, 0), (1, 0, 0), (0, 1, 0)) < 1e-12


def test_dock_clear_of_folded_elbows_and_on_the_glass() -> None:
    """The folded upper arm ends at the elbow; the drone's locating cones stay behind it and
    on the solar glass, ahead of the hopper lid."""
    elbow_x = spec.TURRET_X + spec.L1 * math.cos(math.radians(181))
    h = spec.DOCK_SPAN / 2
    assert spec.DOCK_X + h < elbow_x - 0.06
    assert spec.DOCK_X - h > spec.TOP_REAR + spec.TOP_INSET
    assert spec.TOP_REAR > spec.BIN_X1
