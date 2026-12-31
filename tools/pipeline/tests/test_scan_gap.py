"""Two made-up scans of one room, a known distance apart."""

from __future__ import annotations

from typing import Any

import cv2
import numpy as np
import pytest

pytest.importorskip("open3d")

import scan_gap as sg

W, H, F = 480, 360, 330.0
K = np.array([[F, 0, W / 2], [0, F, H / 2], [0, 0, 1.0]])
SIZE = np.array([4.0, 2.5, 3.0])


def box(cut: int = 24) -> tuple[Any, Any]:
    v, f = [], []
    for axis in range(3):
        for side in (0.0, 1.0):
            u, w = np.meshgrid(np.linspace(0, 1, cut), np.linspace(0, 1, cut))
            p = np.zeros((cut * cut, 3))
            p[:, axis] = side
            p[:, (axis + 1) % 3], p[:, (axis + 2) % 3] = u.ravel(), w.ravel()
            n = len(v) * cut * cut
            v.append(p * SIZE)
            for i in range(cut - 1):
                for j in range(cut - 1):
                    q = n + i * cut + j
                    f += [[q, q + 1, q + cut], [q + 1, q + cut + 1, q + cut]]
    return np.vstack(v), np.array(f)


@pytest.fixture(scope="module")
def walls() -> list[Any]:
    rng = np.random.default_rng(0)
    out = []
    for _ in range(6):
        small = rng.integers(0, 255, (90, 90), np.uint8)
        out.append(cv2.GaussianBlur(cv2.resize(small, (900, 900)), (0, 0), 2))
    return out


def shoot(walls: list[Any], pose: Any) -> Any:
    x, y = np.meshgrid(np.arange(W), np.arange(H))
    rays = np.dstack([x, y, np.ones_like(x)]) @ np.linalg.inv(K).T @ pose[:3, :3].T
    c = pose[:3, 3]
    with np.errstate(divide="ignore", invalid="ignore"):
        t = np.where(rays > 0, (SIZE - c) / rays, -c / rays)
    axis = np.nanargmin(np.where(np.isfinite(t), t, np.inf), axis=2)
    hit = c + rays * np.take_along_axis(t, axis[..., None], 2)
    side = np.take_along_axis(rays, axis[..., None], 2)[..., 0] > 0
    share = np.clip(hit / SIZE, 0, 1) * 899
    u = np.take_along_axis(share, ((axis + 1) % 3)[..., None], 2)[..., 0].astype(int)
    w = np.take_along_axis(share, ((axis + 2) % 3)[..., None], 2)[..., 0].astype(int)
    out = np.zeros((H, W), np.uint8)
    for n in range(6):
        on = (axis == n // 2) & (side == bool(n % 2))
        out[on] = walls[n][w[on], u[on]]
    return out


def scan(walls: list[Any], shift: float, warp: Any) -> tuple[list[sg.Photo], sg.Model]:
    """Photos of the true room; cameras and model both moved by `warp`."""
    v, f = box()
    photos = []
    for n in range(40):
        a = 2 * np.pi * n / 40
        z = np.array([np.cos(a), 0.0, np.sin(a)])
        x = np.cross([0, -1.0, 0], z)
        pose = np.eye(4)
        pose[:3, :3] = np.column_stack([x, np.cross(z, x), z])
        pose[:3, 3] = [2 + shift - 0.6 * np.cos(a), 1.2, 1.5 - 0.6 * np.sin(a)]
        told = pose.copy()
        told[:3, 3] = warp(pose[None, :3, 3])[0]
        photos.append(sg.Photo(shoot(walls, pose), K, told, told, float(n)))
    return photos, sg.Model(warp(v), f)


def test_it_reads_a_known_shift(walls: list[Any]) -> None:
    older = scan(walls, 0.0, lambda p: p)
    newer = scan(walls, 0.15, lambda p: p + np.array([0.06, 0, 0.02]))
    found = sg.report(newer[0], older[0], newer[1], older[1], 20_000)
    gap = found["photos_gap"]
    assert gap["shown"]["median_cm"] == pytest.approx(6.3, abs=0.4)
    assert gap["held_out_rigid"]["median_cm"] < 0.7
    assert found["inside_newer"]["median_cm"] < 0.7
    assert found["shift_cm_xyz"] == pytest.approx([-6, 0, -2], abs=0.5)
    assert found["best_rigid"]["turn_deg"] < 0.2
    # The walls it slid along don't show it: only the photos do.
    assert found["surface"]["shown"]["median_cm"] < 3
    assert found["surface"]["rigid"]["median_cm"] < 0.5


def test_a_scan_of_the_wrong_size_grows_apart(walls: list[Any]) -> None:
    older = scan(walls, 0.0, lambda p: p)
    middle = np.array([2.0, 1.2, 1.5])
    newer = scan(walls, 0.15, lambda p: middle + 0.94 * (p - middle))
    found = sg.report(newer[0], older[0], newer[1], older[1], 20_000)
    near, far = found["by_distance_from_newer_start"][0], found["by_distance_from_newer_start"][-1]
    assert far["median_cm"] > near["median_cm"]
    gap = found["photos_gap"]
    assert found["best_sized"]["size"] == pytest.approx(1 / 0.94, abs=0.01)
    assert gap["held_out_sized"]["median_cm"] < 0.4 * gap["held_out_rigid"]["median_cm"]
