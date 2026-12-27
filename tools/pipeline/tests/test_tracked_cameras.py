"""`solve: false`: the phone's own cameras, for a build while the scan still records."""

import json
import shutil
from pathlib import Path
from typing import Any

import numpy as np
import pytest

import arkit_ingest
import capture_bundle as bundle
import sfm

SIZE = 1920, 1440


def _frame(index: int) -> dict[str, Any]:
    angle = index * 0.1
    pose = np.eye(4)
    pose[:3, :3] = [
        [np.cos(angle), 0, np.sin(angle)],
        [0, 1, 0],
        [-np.sin(angle), 0, np.cos(angle)],
    ]
    pose[:3, 3] = [0.2 * index, 1.4, 0.05 * index]
    return {
        "index": index,
        "timestamp": index * 0.5,
        "transform": pose.reshape(-1).tolist(),
        "intrinsics": [1500.0, 0, 958, 0, 1501, 722, 0, 0, 1],
        "imageWidth": SIZE[0],
        "imageHeight": SIZE[1],
        "trackingState": "normal",
    }


class Context:
    def __init__(self, root: Path) -> None:
        self.work_dir, self.ran = root / "work", list[list[str]]()
        self.root = root
        self.work_dir.mkdir()

    def run(self, argv: list[str]) -> None:
        self.ran.append([str(a) for a in argv])
        if shutil.which("colmap"):
            import subprocess

            subprocess.run(self.ran[-1], check=True, capture_output=True)


def test_the_text_model_holds_the_phones_cameras(tmp_path: Path) -> None:
    ctx, frames = Context(tmp_path), [_frame(n) for n in range(12)]
    arkit_ingest.tracked_model(ctx, frames, tmp_path / "poses", ".jpg")  # type: ignore[arg-type]
    seed = tmp_path / "work" / "arkit-seed"
    images = (seed / "images.txt").read_text().split("\n")[::2][:12]
    for frame, line in zip(frames, images, strict=True):
        number, *pose, camera, name = line.split()
        assert (number, name) == (camera, bundle.frame_name(frame["index"], ".jpg"))
        rotation = sfm.quat_to_matrix([float(v) for v in pose[:4]])
        centre = -rotation.T @ np.array([float(v) for v in pose[4:]])
        assert centre == pytest.approx(np.array(frame["transform"]).reshape(4, 4)[:3, 3])
    assert (seed / "cameras.txt").read_text().splitlines()[0] == (
        "1 PINHOLE 1920 1440 1500.0 1501.0 958.0 722.0"
    )
    assert [run[1] for run in ctx.ran] == ["model_converter"]


@pytest.mark.skipif(not shutil.which("colmap"), reason="needs COLMAP")
def test_colmap_reads_it_back(tmp_path: Path) -> None:
    ctx, frames = Context(tmp_path), [_frame(n) for n in range(12)]
    arkit_ingest.tracked_model(ctx, frames, tmp_path / "poses", ".jpg")  # type: ignore[arg-type]
    model = sfm.read_model(tmp_path / "poses")
    assert model.registered == 12 and model.points3d == 0
    json.dumps([image.to_dict() for image in model.images])
