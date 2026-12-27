"""`solve: false`: the phone's own cameras, for a build while the scan still records."""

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


def test_the_model_holds_the_phones_cameras(tmp_path: Path) -> None:
    frames = [_frame(n) for n in range(12)]
    arkit_ingest.tracked_model(frames, tmp_path, ".jpg")
    model = sfm.read_model(tmp_path)
    assert model.registered == 12 and model.points3d == 0
    for frame, image in zip(frames, model.images, strict=True):
        assert image.name == bundle.frame_name(frame["index"], ".jpg")
        assert image.centre == pytest.approx(np.array(frame["transform"]).reshape(4, 4)[:3, 3])
    assert model.cameras[0].params == (1500.0, 1501.0, 958.0, 722.0)
    assert (model.cameras[0].width, model.cameras[0].height) == SIZE
