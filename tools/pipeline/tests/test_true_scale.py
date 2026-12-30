"""The mesh's size against the phone's LiDAR, on a room scanned with a known path error."""

from __future__ import annotations

import struct
from pathlib import Path
from typing import Any

import numpy as np
import pytest

import sfm
import true_scale

WIDTH, HEIGHT, FOCAL = 1920, 1080, 1325.0
FRAMES = 30


def cast(origin: np.ndarray, rays: np.ndarray) -> np.ndarray:
    """Depth along `rays` from inside a 4 x 2.6 x 3 m room with a box in it."""
    room = np.array([2.0, 1.3, 1.5])
    low, high = np.array([-0.4, 0.5, -0.4]), np.array([0.4, 1.3, 0.4])
    rays = np.where(np.abs(rays) < 1e-12, 1e-12, rays)
    wall = np.where(rays > 0, (room - origin) / rays, (-room - origin) / rays).min(-1)
    one, two = (low - origin) / rays, (high - origin) / rays
    enter, leave = np.minimum(one, two).max(-1), np.maximum(one, two).min(-1)
    return np.asarray(np.where((enter < leave) & (enter > 0), np.minimum(enter, wall), wall))


def quaternion(r: np.ndarray) -> tuple[float, ...]:
    values, vectors = np.linalg.eigh(
        np.array(
            [
                [r[0, 0] + r[1, 1] + r[2, 2], 0, 0, 0],
                [r[2, 1] - r[1, 2], r[0, 0] - r[1, 1] - r[2, 2], 0, 0],
                [r[0, 2] - r[2, 0], r[0, 1] + r[1, 0], r[1, 1] - r[0, 0] - r[2, 2], 0],
                [
                    r[1, 0] - r[0, 1],
                    r[0, 2] + r[2, 0],
                    r[1, 2] + r[2, 1],
                    r[2, 2] - r[0, 0] - r[1, 1],
                ],
            ]
        )
    )
    return tuple(vectors[:, np.argmax(values)].tolist())


def scan(directory: Path, path: float, points: float, walk: float = 1.0) -> dict[str, Any]:
    """A walk whose recorded path is `path` times the real one, triangulated `points` times
    the real size. Returns the LiDAR, which is always true. `walk` shrinks the real walk."""
    rng = np.random.default_rng(0)
    directory.mkdir()
    lidar: dict[str, Any] = {}
    xs, ys = np.meshgrid(np.arange(256) + 0.5, np.arange(144) + 0.5)
    fine = FOCAL * 256 / WIDTH
    rays = np.dstack([(xs - 128) / fine, (ys - 72) / fine, np.ones_like(xs)])
    poses = []
    for n in range(FRAMES):
        t = 2 * np.pi * n / FRAMES
        centre = walk * np.array([0.9 * np.cos(t), 0.15 * np.sin(3 * t), 0.7 * np.sin(t)])
        z = np.array([-np.cos(t + 0.5), 0.25, -np.sin(t + 0.5)])
        z /= np.linalg.norm(z)
        x = np.cross([0, 1, 0], z)
        x /= np.linalg.norm(x)
        rotation = np.array([x, np.cross(z, x), z])
        depth = cast(centre, rays @ rotation) * (1 + rng.normal(0, 0.003, (144, 256)))
        lidar[f"f{n:03d}.depth"] = depth.astype(np.float16)
        lidar[f"f{n:03d}.confidence"] = np.full((144, 256), 2, np.uint8)
        poses.append((rotation, centre))
    with (directory / "cameras.bin").open("wb") as out:
        out.write(struct.pack("<QIiQQ", 1, 1, 1, WIDTH, HEIGHT))
        out.write(struct.pack("<4d", FOCAL, FOCAL, WIDTH / 2, HEIGHT / 2))
    with (directory / "images.bin").open("wb") as out:
        out.write(struct.pack("<Q", FRAMES))
        for n, (rotation, centre) in enumerate(poses):
            shift = -rotation @ (centre * path)
            out.write(struct.pack("<I7dI", n + 1, *quaternion(rotation), *shift, 1))
            out.write(f"f{n:03d}.jpg".encode() + b"\0" + struct.pack("<Q", 0))
    # Points of the walls, each matched in every frame that sees it.
    found = []
    for rotation, centre in poses:
        ray = np.column_stack([rng.uniform(-0.6, 0.6, 60), rng.uniform(-0.35, 0.35, 60)])
        toward = np.column_stack([ray, np.ones(60)]) @ rotation
        found.append(centre + cast(centre, toward)[:, None] * toward)
    with (directory / "points3D.bin").open("wb") as out:
        cloud = np.concatenate(found)
        out.write(struct.pack("<Q", len(cloud)))
        for index, xyz in enumerate(cloud):
            seen = []
            for n, (rotation, centre) in enumerate(poses):
                local = rotation @ (xyz - centre)
                if local[2] <= 0.1:
                    continue
                pixel = np.abs(local[:2] / local[2] * FOCAL)
                clear = cast(centre, (xyz - centre)[None])[0] > 0.99
                if pixel[0] < WIDTH / 2 and pixel[1] < HEIGHT / 2 and clear:
                    seen.append(n + 1)
            out.write(struct.pack("<Q3d3BdQ", index, *(xyz * points), 0, 0, 0, 0.5, len(seen)))
            for image in seen:
                out.write(struct.pack("<II", image, 0))
    return lidar


def test_a_short_path_is_found_twice_and_corrected(tmp_path: Path) -> None:
    lidar = scan(tmp_path / "poses", 0.95, 0.95)
    assert sfm.read_model(tmp_path / "poses").registered == FRAMES
    report = true_scale.measure(tmp_path / "poses", lidar)
    assert report["reason"] is None
    assert report["factor"] == pytest.approx(1 / 0.95, abs=0.005)
    assert report["path"] == pytest.approx(1 / 0.95, abs=0.01)


def test_a_true_path_stays_as_it_is(tmp_path: Path) -> None:
    report = true_scale.measure(tmp_path / "poses", scan(tmp_path / "poses", 1.0, 1.0))
    assert report["factor"] == pytest.approx(1, abs=0.005)


DISAGREE = "the two LiDAR comparisons disagree"


def test_no_correction_when_the_two_comparisons_pull_opposite_ways(tmp_path: Path) -> None:
    report = true_scale.measure(tmp_path / "poses", scan(tmp_path / "poses", 1.03, 0.96))
    assert report["path"] < 1 < report["points"]
    assert report["factor"] == 1 and report["reason"] == DISAGREE


def test_two_comparisons_that_only_differ_in_how_much_give_the_smaller(tmp_path: Path) -> None:
    # A living room, 2026-12-28: 1.022 by the path, 1.046 by the points, corrected by nothing.
    report = true_scale.measure(tmp_path / "poses", scan(tmp_path / "poses", 0.978, 0.95))
    assert report["factor"] == pytest.approx(report["path"], abs=1e-4)
    assert 1.01 < report["factor"] < report["points"] and report["reason"] == DISAGREE


def test_no_correction_when_one_comparison_is_a_failed_solve(tmp_path: Path) -> None:
    report = true_scale.measure(tmp_path / "poses", scan(tmp_path / "poses", 0.97, 0.85))
    assert report["factor"] == 1 and report["reason"] == DISAGREE


def test_a_scan_made_on_the_spot_takes_its_size_from_the_points(tmp_path: Path) -> None:
    # A family room, 2026-12-30: 1.26 by the points, 1.37 by the path, corrected by nothing.
    report = true_scale.measure(tmp_path / "poses", scan(tmp_path / "poses", 0.73, 0.8, 0.3))
    assert report["reason"] is None and report["spot"]
    assert report["factor"] == report["points"] == pytest.approx(1.25, abs=0.02)


def test_points_that_make_the_surfaces_worse_are_not_believed(tmp_path: Path) -> None:
    report = true_scale.measure(tmp_path / "poses", scan(tmp_path / "poses", 1.0, 0.8, 0.3))
    assert report["factor"] == 1 and report["reason"]


def test_a_scan_that_walked_is_not_sized_by_its_points_alone(tmp_path: Path) -> None:
    report = true_scale.measure(tmp_path / "poses", scan(tmp_path / "poses", 0.73, 0.8))
    assert report["factor"] == 1 and report["reason"] == DISAGREE


def test_no_correction_without_lidar(tmp_path: Path) -> None:
    scan(tmp_path / "poses", 0.95, 0.95)
    report = true_scale.measure(tmp_path / "poses", {})
    assert report["factor"] == 1 and report["reason"] == "too few matched points with LiDAR"


def test_scaling_an_obj_moves_only_its_vertices(tmp_path: Path) -> None:
    obj = tmp_path / "a.obj"
    obj.write_text("mtllib a.mtl\nv 1 2 3\nv 0 0 0\nvt 0.5 0.5\nvn 0 0 1\nf 1/1/1 2/1/1 1/1/1\n")
    true_scale.scale_obj(obj, 1.1, [0, 1, 3])
    assert obj.read_text().splitlines() == [
        "mtllib a.mtl",
        "v 1.100000 2.100000 3.000000",
        "v 0.000000 -0.100000 -0.300000",
        "vt 0.5 0.5",
        "vn 0 0 1",
        "f 1/1/1 2/1/1 1/1/1",
    ]


def test_a_lidar_surface_follows_the_path_even_when_the_points_disagree() -> None:
    told = {"factor": 1.0, "reason": "the two LiDAR comparisons disagree", "points": 1.0868}
    fixed = true_scale.for_lidar_surface({**told, "path": 1.0684})
    assert fixed["factor"] == 1.0684 and fixed["reason"] is None
    # No path measured, or one no short walk explains: as before.
    assert true_scale.for_lidar_surface(told) == told
    wild = {**told, "path": 1.3}
    assert true_scale.for_lidar_surface(wild) == wild


def room(size: float = 1.0, walls: int = 6) -> tuple[np.ndarray, np.ndarray]:
    """The room of `cast` without its box, `size` times as large, as twelve big triangles."""
    corners = np.array([[x, y, z] for x in (-2, 2) for y in (-1.3, 1.3) for z in (-1.5, 1.5)])
    quads = [(0, 1, 3, 2), (4, 5, 7, 6), (0, 1, 5, 4), (2, 3, 7, 6), (0, 2, 6, 4), (1, 3, 7, 5)]
    faces = [t for a, b, c, d in quads[:walls] for t in ((a, b, c), (a, c, d))]
    return corners * size, np.array(faces)


def test_missing_walls_and_a_wrong_size_leave_lidar_uncovered(tmp_path: Path) -> None:
    lidar = scan(tmp_path / "poses", 1.0, 1.0)

    def share(vertices: np.ndarray, faces: np.ndarray, size: Any = None) -> float:
        found = true_scale.covered(tmp_path / "poses", lidar, vertices, faces, size)
        assert found is not None
        return found

    whole = share(*room())
    assert whole > 0.8  # the box in the room is not in this surface
    assert share(*room(walls=3)) < 0.8 * whole
    assert share(*room(0.8)) < 0.5 * whole


def test_a_corrected_size_covers_what_the_true_room_does(tmp_path: Path) -> None:
    lidar = scan(tmp_path / "poses", 0.95, 0.95)
    size = {"factor": 1 / 0.95, "centre": [0.0, 0.0, 0.0]}
    grown = true_scale.covered(tmp_path / "poses", lidar, *room(0.95), size)
    assert grown is not None and grown > 0.8
    empty = np.zeros((0, 3))
    assert true_scale.covered(tmp_path / "poses", lidar, empty, empty.astype(int), None) is None
