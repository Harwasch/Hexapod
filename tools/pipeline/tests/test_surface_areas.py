from __future__ import annotations

from pathlib import Path

import numpy as np

import lidar_surface
import surface_areas


def _sheet(size: int) -> tuple[surface_areas.F32, surface_areas.Faces]:
    """A flat square of `size` by `size` cells, one centimetre each."""
    x, y = np.meshgrid(np.arange(size + 1), np.arange(size + 1), indexing="ij")
    points = np.stack([x, y, 0 * x], -1).reshape(-1, 3).astype(np.float32) / 100
    a = (np.arange(size)[:, None] * (size + 1) + np.arange(size)).ravel()
    one = np.stack([a, a + size + 1, a + 1], 1)
    two = np.stack([a + 1, a + size + 1, a + size + 2], 1)
    return np.asarray(points, np.float32), np.concatenate([one, two]).astype(np.int32)


def test_areas_hold_every_point_once_and_about_evenly() -> None:
    points = np.random.default_rng(1).normal(size=(4000, 3)) * [5, 2, 1]
    boxes = surface_areas.areas(points, 4)
    inside = np.array([((points >= b[0]) & (points < b[1])).all(1) for b in boxes])
    assert (inside.sum(0) == 1).all()
    assert inside.sum(1).min() > 900


def test_a_region_reaches_past_its_box_and_stays_finite() -> None:
    points = np.random.default_rng(1).uniform(size=(1000, 3))
    box = surface_areas.areas(points, 2)[0]
    rows = [[float(v) for v in ln.split()] for ln in surface_areas.region(box, points).splitlines()]
    assert np.allclose(rows[:3], np.eye(3))
    high = np.add(rows[3], rows[4])
    inner = np.isfinite(box[1])
    assert np.allclose(high[inner], box[1][inner] + surface_areas.MARGIN_M)
    assert np.isfinite(rows).all()


def test_joined_areas_cover_the_whole_surface_with_only_a_thin_lap(tmp_path: Path) -> None:
    points, faces = _sheet(50)
    lidar_surface.write_ply(tmp_path / "all.ply", points, faces)
    boxes = surface_areas.areas(points.astype(np.float64), 4)
    pieces = [(tmp_path / "all.ply", box) for box in boxes]
    count = surface_areas.join(pieces, tmp_path / "joined.ply")
    joined, triangles = surface_areas.read_ply(tmp_path / "joined.ply")
    assert len(triangles) == count
    assert len(faces) <= count < 1.1 * len(faces)
    middles = {tuple(np.round(m, 4)) for m in joined[triangles].mean(1)}
    assert middles == {tuple(np.round(m, 4)) for m in points[faces].mean(1)}


def test_clean_drops_the_edge_between_two_things_and_keeps_a_slanted_wall() -> None:
    column = np.arange(40, dtype=np.float32)
    wall = np.tile(1 / (0.5 - 0.004 * column), (30, 1))
    assert (surface_areas.clean(wall.astype(np.float32))[1:-1, 1:-1] > 0).all()
    step = np.where(column < 20, 1.0, 2.0) * np.ones((30, 1), np.float32)
    kept = surface_areas.clean(step.astype(np.float32)) > 0
    assert not kept[:, 19:21].any()
    assert kept[:, :18].all()
    assert kept[:, 22:].all()


def test_a_big_point_cloud_gets_fewer_areas(tmp_path: Path) -> None:
    cloud = tmp_path / "dense.ply"
    for gigabytes, count in ((1, 4), (4, 2), (9, 1)):
        with cloud.open("wb") as handle:
            handle.truncate(gigabytes * 2**30)
        assert surface_areas.affordable(4, cloud) == count
