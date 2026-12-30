from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest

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
    # A house across the street, which the sample leaves out, is in the outer boxes.
    assert (np.subtract(rows[3], rows[4])[~np.isfinite(box[0])] < -500).all()


def _area(points: np.ndarray, faces: np.ndarray) -> float:
    a, b, c = (points[faces[:, n]].astype(np.float64) for n in range(3))
    return float(np.linalg.norm(np.cross(b - a, c - a), axis=1).sum() / 2)


@pytest.mark.parametrize("cells", [1, 7, 50])
def test_joined_areas_have_no_gap_and_no_double_layer(tmp_path: Path, cells: int) -> None:
    """Each area comes with triangles of its own, far bigger than the lap."""
    points, _ = _sheet(50)
    boxes = surface_areas.areas(points.astype(np.float64), 4)
    pieces = []
    for number, box in enumerate(boxes):
        own, faces = _sheet(cells + number)
        own = own * np.float32(50 / (cells + number))
        if number % 2:  # the same square, cut into triangles along the other diagonal
            own = own[:, [1, 0, 2]]
            faces = faces[:, ::-1]
        lidar_surface.write_ply(tmp_path / f"{number}.ply", own, faces)
        pieces.append((tmp_path / f"{number}.ply", box))
    count = surface_areas.join(pieces, tmp_path / "joined.ply")
    joined, triangles = surface_areas.read_ply(tmp_path / "joined.ply")
    assert len(triangles) == count
    normal = np.cross(
        joined[triangles[:, 1]] - joined[triangles[:, 0]],
        joined[triangles[:, 2]] - joined[triangles[:, 0]],
    )
    assert (normal[:, 2] > 0).all()
    # Half a metre square, and the lap along the three sides where two areas meet.
    assert 0.25 <= _area(joined, triangles) < 0.25 + 2.2 * surface_areas.LAP_M
    for box in boxes:
        inside = ((joined >= box[0]) & (joined < box[1])).all(1)
        assert inside.any()


def test_a_cut_shares_its_new_corners_and_keeps_the_rest() -> None:
    points, faces = _sheet(4)
    above, kept = surface_areas.cut(points.astype(np.float64), faces.astype(np.int64), 0, 0.015, 1)
    below, rest = surface_areas.cut(points.astype(np.float64), faces.astype(np.int64), 0, 0.015, -1)
    assert _area(above, kept) == pytest.approx(0.025 * 0.04)
    assert _area(below, rest) == pytest.approx(0.015 * 0.04)
    # Five grid lines and four diagonals pass the plane.
    assert len(above) == len(points) + 9
    # Exactly through a row of corners: nothing is made.
    same, part = surface_areas.cut(points.astype(np.float64), faces.astype(np.int64), 0, 0.02, 1)
    assert len(same) == len(points)
    assert len(part) == len(faces) / 2


def test_an_area_without_surface_is_refused(tmp_path: Path) -> None:
    points, faces = _sheet(10)
    lidar_surface.write_ply(tmp_path / "full.ply", points, faces)
    lidar_surface.write_ply(tmp_path / "none.ply", points, faces[:0])
    boxes = surface_areas.areas(points.astype(np.float64), 2)
    names = ("full.ply", "none.ply")
    pieces = [(tmp_path / name, box) for name, box in zip(names, boxes, strict=True)]
    with pytest.raises(lidar_surface.NoSurfaceError):
        surface_areas.join(pieces, tmp_path / "joined.ply")


def test_a_face_of_corners_that_are_not_there_is_refused(tmp_path: Path) -> None:
    points, faces = _sheet(3)
    for wrong in (-1, len(points)):
        bad = faces.copy()
        bad[2, 1] = wrong
        lidar_surface.write_ply(tmp_path / "bad.ply", points, bad)
        with pytest.raises(ValueError, match="corners"):
            surface_areas.read_ply(tmp_path / "bad.ply")


def test_triangles_go_where_the_surface_is() -> None:
    rng = np.random.default_rng(1)
    # As many points on a small thing seen often as on a wide floor.
    small = rng.uniform(size=(5000, 3)) * [0.2, 0.2, 0.2]
    floor = rng.uniform(size=(5000, 3)) * [4, 3, 0.01] + [1, 0, 0]
    points = np.concatenate([small, floor])
    given = surface_areas.shares(surface_areas.areas(points, 2), points)
    assert sum(given) == pytest.approx(1)
    assert given[1] > 0.8


def test_clean_drops_the_edge_between_two_things_and_keeps_a_slanted_wall() -> None:
    column = np.arange(40, dtype=np.float32)
    wall = np.tile(1 / (0.5 - 0.004 * column), (30, 1))
    assert (surface_areas.clean(wall.astype(np.float32))[1:-1, 1:-1] > 0).all()
    step = np.where(column < 20, 1.0, 2.0) * np.ones((30, 1), np.float32)
    kept = surface_areas.clean(step.astype(np.float32)) > 0
    assert not kept[:, 19:21].any()
    assert kept[:, :18].all()
    assert kept[:, 22:].all()


def cloud(path: Path, points: np.ndarray, photos: np.ndarray, weights: bool = True) -> None:
    """A fused cloud as DensifyPointCloud writes it; `photos` see each point."""
    header = (
        f"ply\nformat binary_little_endian 1.0\nelement vertex {len(points)}\n"
        "property float32 x\nproperty float32 y\nproperty float32 z\n"
        "property uint8 red\nproperty uint8 green\nproperty uint8 blue\n"
        "property list uint8 uint32 view_indices\n"
        + "property list uint8 float32 view_weights\n" * weights
        + "end_header\n"
    )
    rows = []
    for number, (point, count) in enumerate(zip(points, photos, strict=True)):
        size = bytes([count])
        rows.append(point.astype("<f4").tobytes() + b"rgb" + size)
        rows.append((np.arange(count) + number).astype("<u4").tobytes())
        if weights:
            rows.append(size + np.ones(count, "<f4").tobytes())
    path.write_bytes(header.encode() + b"".join(rows))


@pytest.mark.parametrize("weights", [True, False])
def test_each_area_gets_its_own_points_whole(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, weights: bool
) -> None:
    monkeypatch.setattr(surface_areas, "CHUNK", 700)
    rng = np.random.default_rng(1)
    points = rng.uniform(size=(3000, 3)) * [4, 3, 1]
    photos = rng.integers(2, 40, 3000)
    cloud(tmp_path / "dense.ply", points, photos, weights)
    boxes = surface_areas.areas(points, 4)
    targets = [tmp_path / f"{n}.ply" for n in range(4)]
    counts = surface_areas.split(tmp_path / "dense.ply", boxes, targets)
    whole = points.astype(np.float32)
    for box, target, count in zip(boxes, targets, counts, strict=True):
        near = (whole >= box[0] - surface_areas.MARGIN_M) & (
            whole <= box[1] + surface_areas.MARGIN_M
        )
        kept = np.flatnonzero(near.all(1))
        assert count == len(kept) < 3000
        data = target.read_bytes()
        header, body = data.split(b"end_header\n", 1)
        assert int(header.split(b"element vertex ")[1].split()[0]) == count
        found = []
        at = 0
        while at < len(body):
            seen_by = body[at + 15]
            first = int(np.frombuffer(body[at + 16 : at + 20], "<u4")[0])
            assert np.array_equal(np.frombuffer(body[at : at + 12], "<f4"), whole[first])
            assert seen_by == photos[first]
            found.append(first)
            at += 16 + 4 * seen_by + weights * (1 + 4 * seen_by)
        assert at == len(body)
        assert sorted(found) == kept.tolist()


@pytest.mark.parametrize("change", [lambda d: d[:-5], lambda d: d + b"more"])
def test_a_damaged_cloud_is_refused(tmp_path: Path, change: Callable[[bytes], bytes]) -> None:
    points = np.random.default_rng(1).uniform(size=(100, 3))
    cloud(tmp_path / "dense.ply", points, np.full(100, 3))
    (tmp_path / "dense.ply").write_bytes(change((tmp_path / "dense.ply").read_bytes()))
    boxes = surface_areas.areas(points, 2)
    with pytest.raises((ValueError, IndexError)):
        surface_areas.split(tmp_path / "dense.ply", boxes, [tmp_path / "0", tmp_path / "1"])


def test_only_as_many_areas_run_at_once_as_fit() -> None:
    # The 104 second scan these numbers come from, with a tenth more points.
    assert surface_areas.together([16_600_000, 17_000_000, 14_300_000, 15_800_000]) == 4
    assert surface_areas.together([40_000_000] * 4) == 2
    assert surface_areas.together([400_000_000] * 4) == 1
    # The biggest decide, and points closer together need more.
    assert surface_areas.together([60_000_000, 60_000_000, 1_000_000, 1_000_000]) == 1
    assert surface_areas.together([16_600_000] * 4, 2.5) == 1


def test_lists_of_different_lengths_are_refused(tmp_path: Path) -> None:
    points = np.random.default_rng(1).uniform(size=(100, 3))
    path = tmp_path / "dense.ply"
    cloud(path, points, np.full(100, 3))
    data = bytearray(path.read_bytes())
    data[data.index(b"end_header\n") + 11 + 16 + 12] = 2
    path.write_bytes(data)
    with pytest.raises(ValueError, match="different lengths"):
        surface_areas.split(path, surface_areas.areas(points, 2), [tmp_path / "0", tmp_path / "1"])
