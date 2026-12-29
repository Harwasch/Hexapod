"""Focus area builds only its own surroundings: which photos, which box, which commands."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import numpy as np
import pytest
from test_true_scale import scan

import fill_depth
import focus_region
import model_scan
import sfm
import true_scale
from contracts import StageContext


def looked_at(poses: Path, lidar: dict[str, Any], frame: int) -> np.ndarray:
    """The world point in the middle of one photo."""
    image = sfm.read_model(poses).images[frame]
    depth = float(lidar[f"{Path(image.name).stem}.depth"][72, 128])
    return np.asarray(image.rotation.T @ (np.array([0, 0, depth]) - np.asarray(image.tvec)))


def test_keeps_the_photos_that_see_the_sphere(tmp_path: Path) -> None:
    poses = tmp_path / "poses"
    lidar = scan(poses, 1.0, 1.0)
    images = sfm.read_model(poses).images
    centre = looked_at(poses, lidar, 0)
    near, rest = focus_region.photos(poses, (centre, 0.2), lidar)
    assert images[0].name in near
    assert len(near) >= 3 and len(rest) >= 3
    assert sorted(near + rest) == sorted(i.name for i in images)
    # Every photo left out has the sphere's middle outside its picture or behind something.
    camera = sfm.read_model(poses).cameras[0]
    for image in images:
        x, y, z = image.rotation @ centre + np.asarray(image.tvec)
        u = camera.focal_px * x / z + camera.width / 2
        v = camera.focal_px * y / z + camera.height / 2
        if z > 0 and 0 < u < camera.width and 0 < v < camera.height:
            assert image.name in near


def test_a_wall_between_hides_the_sphere_only_where_there_is_lidar(tmp_path: Path) -> None:
    poses = tmp_path / "poses"
    lidar = scan(poses, 1.0, 1.0)
    image = sfm.read_model(poses).images[0]
    surface = looked_at(poses, lidar, 0)
    behind = surface + 2 * (surface - image.centre) / np.linalg.norm(surface - image.centre)
    assert image.name not in focus_region.photos(poses, (behind, 0.2), lidar)[0]
    assert image.name in focus_region.photos(poses, (behind, 0.2), {})[0]


def test_the_sphere_goes_back_to_the_size_the_cameras_have() -> None:
    size = {"factor": 1.06, "centre": [1.0, 2.0, 3.0]}
    drawn = np.array([2.06, 2.0, 3.0])
    centre, radius = focus_region.unscaled((drawn, 0.53), size)
    assert centre == pytest.approx([2.0, 2.0, 3.0])
    assert radius == pytest.approx(0.5)
    assert focus_region.unscaled((drawn, 0.53), None)[1] == 0.53


def test_the_box_holds_the_sphere_with_room_to_crop() -> None:
    rows = [
        [float(v) for v in line.split()]
        for line in focus_region.box((np.array([1.0, 2.0, 3.0]), 0.8)).splitlines()
    ]
    assert rows[:3] == np.eye(3).tolist()
    assert rows[3] == [1.0, 2.0, 3.0]
    assert rows[4] == pytest.approx([1.0] * 3)
    assert focus_region.reach((np.zeros(3), 10.0)) == 10.5


class Context:
    attempt = 1

    def __init__(self, root: Path) -> None:
        self.root = root
        self.work_dir = root / "work"
        self.work_dir.mkdir()
        self.steps: list[list[str]] = []

    def param(self, name: str, default: Any = None) -> Any:
        return {"fill_lidar": True}.get(name, default)

    def has_input(self, name: str) -> bool:
        return (self.root / name).exists()

    def input(self, name: str) -> Path:
        return self.root / name

    def log(self, message: str) -> None:
        pass

    def run(self, argv: list[str]) -> None:
        self.steps.append(argv)


def built(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, shift: float) -> Context:
    lidar = scan(tmp_path / "poses", 1.0, 1.0)
    np.savez(tmp_path / "lidar.npz", **lidar)
    centre = looked_at(tmp_path / "poses", lidar, 0) + shift
    ctx = Context(tmp_path)

    def fill(*_: Any, threads: int = 1) -> dict[str, float]:
        ctx.steps.append(["fill"])
        return {}

    monkeypatch.setattr(fill_depth, "fill", fill)
    model_scan.openmvs(cast(StageContext, ctx), focus=(centre, 0.8))
    return ctx


def test_only_the_area_is_estimated_fused_and_built(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = built(tmp_path, monkeypatch, 0.0)
    assert [" ".join(step[:2]) for step in ctx.steps] == [
        "colmap image_deleter",
        "colmap image_undistorter",
        "InterfaceCOLMAP -i",
        "DensifyPointCloud scene.mvs",
        "DensifyPointCloud region.mvs",
        "fill",
        "DensifyPointCloud region.mvs",
        "ReconstructMesh dense.mvs",
        "RefineMesh dense.mvs",
        "TextureMesh dense.mvs",
    ]
    undistort = ctx.steps[1]
    assert undistort[undistort.index("--input_path") + 1] == str(ctx.work_dir / "near")
    dropped = (ctx.work_dir / "far.txt").read_text().split()
    assert 0 < len(dropped) < 30
    region = ctx.steps[3]
    assert region[region.index("--import-roi-file") + 1] == "roi.txt"
    assert (ctx.work_dir / "roi.txt").exists()


def test_too_few_photos_of_the_area_builds_the_whole_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = built(tmp_path, monkeypatch, 50.0)
    assert "image_deleter" not in [step[1] for step in ctx.steps if len(step) > 1]
    assert not any("region.mvs" in step for step in ctx.steps)


def test_resize_is_undone_exactly(tmp_path: Path) -> None:
    obj = tmp_path / "a.obj"
    obj.write_text("v 2 2 3\n")
    true_scale.scale_obj(obj, 1.06, [1.0, 2.0, 3.0])
    grown = np.array([float(v) for v in obj.read_text().split()[1:4]])
    size = {"factor": 1.06, "centre": [1.0, 2.0, 3.0]}
    assert focus_region.unscaled((grown, 1.0), size)[0] == pytest.approx([2, 2, 3], abs=1e-5)
