"""LiDAR and solved cameras into one surface: size, side, noise and refusals."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

import lidar_surface
import mesh_lods
import sfm

WIDTH, HEIGHT = 128, 96
CAMERA = sfm.Camera(
    id=1,
    model="OPENCV",
    width=1920,
    height=1440,
    params=(1400.0, 1400.0, 960.0, 720.0, 0.02, 0.0, 0.0, 0.0),
    param_names=("fx", "fy", "cx", "cy", "k1", "k2", "p1", "p2"),
)
#: A room seen from inside, and a ball in it.
LOW, HIGH = np.array([-2.0, -1.2, -1.5]), np.array([2.0, 1.2, 1.5])
BALL, RADIUS = np.array([0.3, 0.2, 0.1]), 0.4


def cast(origin: np.ndarray, rays: np.ndarray) -> np.ndarray:
    """Distance along each ray (whose camera z is 1) to the nearest thing."""
    with np.errstate(divide="ignore"):
        wall = np.where(rays > 0, (HIGH - origin) / rays, (LOW - origin) / rays).min(-1)
    a = (rays**2).sum(-1)
    b = rays @ (origin - BALL)
    root = b * b - a * (((origin - BALL) ** 2).sum() - RADIUS**2)
    hit = (-b - np.sqrt(np.maximum(root, 0))) / a
    return np.asarray(np.where((root > 0) & (hit > 0), np.minimum(hit, wall), wall))


def scan(noise: float = 0.0, scale: float = 1.0) -> tuple[sfm.Model, dict[str, np.ndarray]]:
    rays = lidar_surface._rays(CAMERA, WIDTH, HEIGHT)
    rng = np.random.default_rng(1)
    images, planes = [], {}
    for i in range(48):
        turn, tilt = i * 2 * np.pi / 16, (-0.6, 0.0, 0.6)[i // 16]
        forward = np.array([np.cos(turn) * np.cos(tilt), np.sin(tilt), np.sin(turn) * np.cos(tilt)])
        right = np.cross([0, 1, 0], forward)
        right /= np.linalg.norm(right)
        rotation = np.stack([right, np.cross(forward, right), forward])
        origin = np.array([-1.0, 0, -0.6]) - 0.3 * forward
        w = np.sqrt(max(1 + np.trace(rotation), 1e-9)) / 2
        q = (
            (
                w,
                *(
                    np.array(
                        [
                            rotation[2, 1] - rotation[1, 2],
                            rotation[0, 2] - rotation[2, 0],
                            rotation[1, 0] - rotation[0, 1],
                        ]
                    )
                    / (4 * w)
                ),
            )
            if w > 0.05
            else None
        )
        if q is None:
            continue
        depth = cast(origin, rays @ rotation) + rng.normal(0, noise, (HEIGHT, WIDTH))
        name = f"frame_{i:08d}"
        t = -rotation @ origin * scale
        images.append(sfm.Image(i + 1, name + ".jpg", q, tuple(t), 1, 0, 0))
        planes[f"{name}.depth"] = depth.astype(np.float16)
        planes[f"{name}.confidence"] = np.full((HEIGHT, WIDTH), 2, np.uint8)
    return sfm.Model((CAMERA,), tuple(images), 0, 0.0), planes


def distance(points: np.ndarray) -> np.ndarray:
    wall = np.minimum(points - LOW, HIGH - points).min(1)
    return np.asarray(
        np.minimum(np.abs(wall), np.abs(np.linalg.norm(points - BALL, axis=1) - RADIUS))
    )


@pytest.mark.parametrize("scale", [1.0, 0.96])
def test_surface_is_where_the_room_is(scale: float) -> None:
    vertices, faces = lidar_surface.fuse(*scan(noise=0.005, scale=scale), voxel=0.03, scale=scale)
    vertices, faces = lidar_surface.drop_specks(vertices, faces)
    off = distance(vertices / scale)
    assert np.median(off) < 0.005 and np.percentile(off, 95) < 0.03
    # Most of the room: 4 walls, floor, ceiling and the ball are 48 square metres.
    a, b, c = (vertices[faces[:, i]] for i in range(3))
    normal = np.cross(b - a, c - a)
    assert 24 < np.linalg.norm(normal, axis=1).sum() / 2 / scale**2 < 55
    # The side with free space is the front, or the texture lands on the back.
    middle = (a + b + c) / 3 / scale
    on_ball = np.abs(np.linalg.norm(middle - BALL, axis=1) - RADIUS) < 0.01
    assert on_ball.sum() > 100
    outward = (normal * (middle - BALL)).sum(1)[on_ball] > 0
    assert outward.mean() > 0.99
    wall = middle[:, 0] > HIGH[0] - 0.01
    # By area: where the wall lies on a grid plane some triangles are slivers seen edge-on.
    across = normal[wall, 0]
    assert across[across > 0].sum() < 0.01 * -across[across < 0].sum()


def fans(faces: np.ndarray) -> np.ndarray:
    """How many separate fans of triangles meet at each vertex, walking edge to edge."""
    owners: dict[tuple[int, int], list[int]] = {}
    for f, face in enumerate(faces.tolist()):
        for k in range(3):
            owners.setdefault(tuple(sorted((face[k], face[k - 1]))), []).append(f)
    assert max(map(len, owners.values())) <= 2
    parent = {(f, v): (f, v) for f, face in enumerate(faces.tolist()) for v in face}

    def root(x: tuple[int, int]) -> tuple[int, int]:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for edge, both in owners.items():
        for v in edge:
            parent[root((both[0], v))] = root((both[-1], v))
    return np.bincount([v for f, v in parent if root((f, v)) == (f, v)])


@pytest.mark.parametrize("noise", [0.0, 0.02])
def test_every_vertex_can_be_walked_around(noise: float) -> None:
    rough = lidar_surface.fuse(*scan(noise=noise), voxel=0.05)
    vertices, faces = lidar_surface.separate(*rough)
    # Nothing is lost but a few triangles, and nothing moves.
    assert len(rough[1]) * 0.99 < len(faces) <= len(rough[1])
    assert (fans(faces) == 1).all()
    assert {tuple(v) for v in vertices.tolist()} <= {tuple(v) for v in rough[0].tolist()}


def test_two_sheets_touching_at_a_point_or_an_edge_come_apart() -> None:
    point = np.array([[0, 1, 2], [0, 3, 4]], np.int32)
    edge = np.array([[0, 1, 2], [1, 0, 3], [0, 1, 4], [1, 0, 5]], np.int32)
    vertices = np.arange(18, dtype=np.float32).reshape(6, 3)
    assert len(lidar_surface.separate(vertices[:5], point)[0]) == 6
    apart, faces = lidar_surface.separate(vertices, edge)
    assert len(faces) == 4 and (fans(faces) == 1).all()
    assert np.array_equal(apart[faces], vertices[edge])


def test_one_frame_is_not_enough_and_a_wild_guess_does_not_count() -> None:
    model, planes = scan()
    with pytest.raises(lidar_surface.NoSurfaceError):
        lidar_surface.fuse(sfm.Model(model.cameras, model.images[:1], 0, 0.0), planes)
    for name in planes:
        if name.endswith(".confidence"):
            planes[name][:] = 0
    with pytest.raises(lidar_surface.NoSurfaceError):
        lidar_surface.fuse(model, planes)


def test_unsure_readings_fill_in_but_sure_ones_decide() -> None:
    model, planes = scan()
    for i, name in enumerate(sorted(n for n in planes if n.endswith(".confidence"))):
        if i % 2:  # Every other frame is unsure, and 4 cm too far.
            planes[name][:] = 1
            planes[name.replace("confidence", "depth")] += np.float16(0.04)
    vertices, _ = lidar_surface.fuse(model, planes, voxel=0.03)
    assert np.median(distance(vertices)) < 0.01


def test_steep_surfaces_stay_and_pixels_between_two_things_go() -> None:
    rays = lidar_surface._rays(CAMERA, WIDTH, HEIGHT)
    sure = np.full((HEIGHT, WIDTH), 2, np.uint8)
    # A floor seen at 80 degrees from square, which a plain depth step would refuse.
    normal = np.array([0.0, np.sin(np.radians(80)), np.cos(np.radians(80))])
    floor = 1.0 / np.maximum(rays @ normal, 0.2)
    seen = (floor < 4.9) & (floor > 0.2)
    kept = lidar_surface.trust(floor.astype(np.float32), sure) > 0
    assert kept[seen].mean() > 0.95
    edge = np.full((HEIGHT, WIDTH), 1.0, np.float32)
    edge[:, 60:] = 2.0
    edge[:, 60] = 1.5
    assert (lidar_surface.trust(edge, sure)[1:-1, 59:62] == 0).all()
    assert (lidar_surface.trust(edge, sure)[:, :58] == 1).all()


def test_frames_between_the_photos_hang_on_the_nearest_solved_camera(tmp_path: Path) -> None:
    """The phone's own frame is turned, moved and 4 % smaller than the solved one."""
    import fill_depth

    model, planes = scan(scale=1.04)
    turn = np.array([[0.0, 0, 1], [0, 1, 0], [-1, 0, 0]])
    log = []
    for n, image in enumerate(model.images):
        stem = Path(image.name).stem
        transform = np.eye(4)
        transform[:3, :3] = turn @ image.rotation.T @ np.diag([1.0, -1, -1])
        transform[:3, 3] = turn @ image.centre / 1.04 + [5, 0, 2]
        planes[f"{stem}.depth"].astype("<f2").tofile(tmp_path / f"{stem}.f16")
        planes[f"{stem}.confidence"].tofile(tmp_path / f"{stem}.u8")
        log.append(
            {
                "timestamp": n * 0.2,
                "transform": transform.ravel().tolist(),
                "depth": {
                    "file": f"{stem}.f16",
                    "confidence": f"{stem}.u8",
                    "width": WIDTH,
                    "height": HEIGHT,
                },
            }
        )
    kept = model.images[::4]
    rows, names = log[::4], [i.name for i in kept]
    assert fill_depth.save_lidar(tmp_path, rows, names, tmp_path / "l.npz", log) == len(kept)
    few = sfm.Model(model.cameras, kept, 0, 0.0)
    with np.load(tmp_path / "l.npz") as lidar:
        seen = list(lidar_surface.views(few, lidar, 1.04))
        assert len(seen) == len(model.images)
        truth = {tuple(np.round(-i.rotation.T @ i.tvec, 3)) for i in model.images}
        for view in seen:
            assert tuple(np.round(-view.rotation.T @ view.tvec, 3) + 0.0) in truth
        vertices, faces = lidar_surface.fuse(few, lidar, voxel=0.03, scale=1.04)
    assert np.percentile(distance(vertices / 1.04), 95) < 0.03
    alone = {k: v for k, v in planes.items() if Path(k.split(".")[0] + ".jpg").name in names}
    assert len(faces) > 1.3 * len(lidar_surface.fuse(few, alone, voxel=0.03, scale=1.04)[1])


def test_specks_go_and_the_file_reads_back(tmp_path: Path) -> None:
    grid = np.arange(400).reshape(20, 20)
    corner = grid[:-1, :-1].ravel()
    sheet = np.concatenate(
        [
            np.stack([corner, corner + 1, corner + 20], 1),
            np.stack([corner + 1, corner + 21, corner + 20], 1),
        ]
    )
    faces = np.concatenate([[[400, 401, 402]], sheet]).astype(np.int32)
    vertices = np.random.default_rng(0).random((403, 3), np.float32)
    kept, triangles = lidar_surface.drop_specks(vertices, faces)
    assert len(kept) == 400 and len(triangles) == len(sheet)
    assert np.array_equal(kept[triangles], vertices[sheet])
    lidar_surface.write_ply(tmp_path / "a.ply", kept, triangles)
    assert mesh_lods.ply_faces(tmp_path / "a.ply") == len(sheet)
    data = (tmp_path / "a.ply").read_bytes()
    assert len(data) - data.index(b"end_header\n") - 11 == 400 * 12 + len(sheet) * 13
