"""LiDAR into photo-depth holes: the .dmap format, sampling geometry and the guards."""

from __future__ import annotations

import struct
from pathlib import Path
from typing import Any

import numpy as np
import pytest

import fill_depth
import phone_depth
import sfm

W, H = 96, 72
CAMERA = sfm.Camera(
    id=1,
    model="OPENCV",
    width=1920,
    height=1440,
    params=(1400.0, 1400.0, 960.0, 720.0, 0.02, 0.0, 0.0, 0.0),
    param_names=("fx", "fy", "cx", "cy", "k1", "k2", "p1", "p2"),
)
NORMAL = np.array([0.0, 0.3, -1.0]) / np.hypot(0.3, 1.0)


def plane_depth(k: np.ndarray, width: int, height: int, camera: sfm.Camera | None) -> np.ndarray:
    """Depth of the plane NORMAL . X = -2 through a pinhole, or through `camera`'s lens."""
    px, py = np.meshgrid(np.arange(width) + 0.5, np.arange(height) + 0.5)
    x, y = (px - k[0, 2]) / k[0, 0], (py - k[1, 2]) / k[1, 1]
    if camera is not None:
        # Undo the lens by fixed-point iteration.
        u, v = x.copy(), y.copy()
        for _ in range(20):
            r = 1 + 0.02 * (x * x + y * y)
            x, y = u / r, v / r
    return np.asarray(-2.0 / (x * NORMAL[0] + y * NORMAL[1] + NORMAL[2]))


def dmap(depth: np.ndarray) -> fill_depth.DepthMap:
    # The undistorted pinhole at depth-map size, in OpenMVS's centre-at-integer pixels.
    k = np.array([[70.0, 0, W / 2 - 0.5], [0, 70.0, H / 2 - 0.5], [0, 0, 1]])
    return fill_depth.DepthMap(
        flags=7,
        padding=0,
        image_size=(W, H),
        image=b"images/frame_00000000.jpg",
        ids=np.arange(3, dtype="<u4").tobytes(),
        k=k,
        pose=bytes(96),
        depth=depth.astype(np.float32),
        normal=np.zeros((H, W, 3), np.float32),
        confidence=np.full((H, W), 0.9, np.float32),
        views=b"",
    )


def truth() -> np.ndarray:
    return plane_depth(np.array([[70.0, 0, W / 2], [0, 70.0, H / 2], [0, 0, 1]]), W, H, None)


def lidar_plane() -> np.ndarray:
    sx = 256 / 1920
    k = np.array([[1400 * sx, 0, 128], [0, 1400 * sx, 96], [0, 0, 1]])
    return plane_depth(k, 256, 192, CAMERA).astype(np.float32)


@pytest.fixture
def scene(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(sfm, "_read_cameras", lambda _: (CAMERA,))
    image = sfm.Image(1, "frame_00000000.jpg", (1, 0, 0, 0), (0, 0, 0), 1, 0, 0)
    monkeypatch.setattr(sfm, "_read_images", lambda _: (image,))
    return tmp_path


def run(
    scene: Path, photo: np.ndarray, **lidar: Any
) -> tuple[fill_depth.DepthMap, dict[str, float]]:
    fill_depth.write_dmap(scene / "depth0000.dmap", dmap(photo))
    planes = {
        "frame_00000000.depth": lidar.get("depth", lidar_plane()),
        "frame_00000000.confidence": lidar.get("confidence", np.full((192, 256), 2, np.uint8)),
    }
    report = fill_depth.fill(scene, scene, planes)
    return fill_depth.read_dmap(scene / "depth0000.dmap"), report


def test_dmap_matches_openmvs_layout(tmp_path: Path) -> None:
    path = tmp_path / "depth0000.dmap"
    fill_depth.write_dmap(path, dmap(truth()))
    data = path.read_bytes()
    # HeaderDepthDataRaw: u16 name, u8 type, u8 padding, 4 x u32, 2 x f32.
    assert data[:4] == b"DR\x07\x00"
    assert struct.unpack_from("<4I", data, 4) == (W, H, W, H)
    assert len(data) == 28 + 2 + 25 + 4 + 12 + 21 * 8 + W * H * 4 * 5
    again = fill_depth.read_dmap(path)
    fill_depth.write_dmap(path, again)
    assert path.read_bytes() == data
    path.write_bytes(data[:-1])
    with pytest.raises(ValueError, match="truncated"):
        fill_depth.read_dmap(path)


def test_holes_take_the_lidar_surface_and_photo_depth_is_untouched(scene: Path) -> None:
    photo = truth()
    photo[20:50, 30:60] = 0
    got, report = run(scene, photo)
    hole = photo == 0
    np.testing.assert_array_equal(got.depth[~hole], photo[~hole].astype(np.float32))
    assert report["lidarFilledShare"] == 1.0
    # Within a millimetre of the true plane, through the phone's distorted lens.
    np.testing.assert_allclose(got.depth[hole], truth()[hole], atol=1e-3)
    assert got.normal is not None and got.confidence is not None
    np.testing.assert_allclose(got.normal[hole] @ NORMAL, 1, atol=1e-3)
    assert set(got.confidence[hole].tolist()) == {np.float32(fill_depth.CONFIDENCE)}


def test_lidar_is_scaled_to_the_photo_depth(scene: Path) -> None:
    photo = truth() * 1.02
    photo[20:50, 30:60] = 0
    got, report = run(scene, photo)
    hole = photo == 0
    assert report["lidarScale"] == pytest.approx(1.02, abs=1e-3)
    np.testing.assert_allclose(got.depth[hole], 1.02 * truth()[hole], atol=2e-3)


@pytest.mark.parametrize("scale", [0.9, 1.1])
def test_a_frame_whose_depths_disagree_is_left_alone(scene: Path, scale: float) -> None:
    photo = truth() * scale
    photo[20:50, 30:60] = 0
    got, report = run(scene, photo)
    assert report["lidarFrames"] == 0
    np.testing.assert_array_equal(got.depth, photo.astype(np.float32))


def test_a_frame_far_from_the_measured_scale_takes_the_lidar(
    scene: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    names = [f"frame_{i:08d}.jpg" for i in range(3)]
    images = tuple(sfm.Image(i, n, (1, 0, 0, 0), (0, 0, 0), 1, 0, 0) for i, n in enumerate(names))
    monkeypatch.setattr(sfm, "_read_images", lambda _: images)
    planes = {}
    for index, (name, scale) in enumerate(zip(names, (0.93, 0.93, 1.0), strict=True)):
        photo = truth() * scale
        photo[20:50, 30:60] = 0
        one = dmap(photo)
        one.image = f"images/{name}".encode()
        fill_depth.write_dmap(scene / f"depth{index:04d}.dmap", one)
        planes[f"{Path(name).stem}.depth"] = lidar_plane()
        planes[f"{Path(name).stem}.confidence"] = np.full((192, 256), 2, np.uint8)
    report = fill_depth.fill(scene, scene, planes, 0.93)
    assert report["lidarFrames"] == 3 and report["lidarReplacedFrames"] == 1
    filled = fill_depth.read_dmap(scene / "depth0000.dmap").depth[20:50, 30:60]
    np.testing.assert_allclose(filled, 0.93 * truth()[20:50, 30:60], atol=2e-3)
    # Photo depth at the wrong scale: the LiDAR everywhere, at the scan's scale.
    whole = fill_depth.read_dmap(scene / "depth0002.dmap")
    np.testing.assert_allclose(whole.depth, 0.93 * truth(), atol=2e-2)
    np.testing.assert_allclose(whole.depth[10:62, 10:86], 0.93 * truth()[10:62, 10:86], atol=2e-3)


def test_unsure_far_and_edge_pixels_are_not_used(scene: Path) -> None:
    photo = truth()
    photo[:, 48:] = 0
    unsure = np.full((192, 256), 2, np.uint8)
    unsure[:, 128:] = 1
    got, _ = run(scene, photo, confidence=unsure)
    assert not got.depth[:, 50:].any()
    depth = lidar_plane()
    depth[:, 200:] = 9.0
    got, _ = run(scene, photo, depth=depth)
    assert got.depth.max() < fill_depth.FAR_M
    step = np.full((9, 9), 2.0, np.float32)
    step[:, 5:] = 2.5
    trusted = fill_depth.trusted(step, np.full((9, 9), 2, np.uint8))
    assert not trusted[:, 4:6].any() and trusted[:, :4].all() and trusted[:, 6:].all()


def test_saved_lidar_round_trips_by_frame_name(tmp_path: Path) -> None:
    (tmp_path / "d.f16").write_bytes(np.array([[1.5, np.nan]], "<f2").tobytes())
    (tmp_path / "c.u8").write_bytes(bytes([2, 0]))
    row = {"depth": {"file": "d.f16", "confidence": "c.u8", "width": 2, "height": 1}}
    names = ["frame_00000000.jpg", "frame_00000001.jpg"]
    assert fill_depth.save_lidar(tmp_path, [row, {}], names, tmp_path / "lidar.npz") == 1
    with np.load(tmp_path / "lidar.npz") as saved:
        assert sorted(saved.files) == ["frame_00000000.confidence", "frame_00000000.depth"]
        assert saved["frame_00000000.depth"].tolist() == [[1.5, 0.0]]
    assert phone_depth.metres(tmp_path / "d.f16", 2, 1).shape == (1, 2)


def test_filling_side_by_side_from_the_file_gives_the_same_maps(
    scene: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    names = [f"frame_{i:08d}.jpg" for i in range(6)]
    images = tuple(sfm.Image(i, n, (1, 0, 0, 0), (0, 0, 0), 1, 0, 0) for i, n in enumerate(names))
    monkeypatch.setattr(sfm, "_read_images", lambda _: images)
    planes: dict[str, Any] = {}
    for i, name in enumerate(names):
        stem = Path(name).stem
        planes[f"{stem}.depth"] = lidar_plane() * (1 + 0.004 * i)
        planes[f"{stem}.confidence"] = np.full((192, 256), 2, np.uint8)
    np.savez_compressed(scene / "lidar.npz", **planes)
    results = []
    for threads in (1, 4):
        for i, name in enumerate(names):
            photo = truth()
            photo[20 : 30 + i, 30:60] = 0
            one = dmap(photo)
            one.image = f"images/{name}".encode()
            fill_depth.write_dmap(scene / f"depth{i:04d}.dmap", one)
        with np.load(scene / "lidar.npz") as lidar:
            report = fill_depth.fill(scene, scene, lidar, threads=threads)
        results.append((report, [p.read_bytes() for p in sorted(scene.glob("*.dmap"))]))
    assert results[0] == results[1]
    assert results[0][0]["lidarFrames"] == 6
    assert not list(scene.glob("*.npy"))
