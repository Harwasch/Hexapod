"""A window's number stands in for its depth, so the winning window is visible."""

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from PIL import Image

import guess_depth


@pytest.mark.parametrize("count,starts", [(5, [0]), (36, [0, 12]), (39, [0, 12, 15])])
def test_only_the_most_central_guess_survives(
    tmp_path: Path, count: int, starts: list[int]
) -> None:
    images, work = tmp_path / "images", tmp_path / "work"
    images.mkdir()
    work.mkdir()
    names = [f"{i:02}.png" for i in range(count)]
    for i, name in enumerate(names):
        Image.new("RGB", (504, 8), (i, 0, 0)).save(images / name)
    poses = np.tile(np.eye(4), (count, 1, 1))
    poses[:, 0, 3] = np.arange(count)
    np.savez(work / "cameras.npz", names=names, extrinsics=poses, intrinsics=poses[:, :3, :3])
    seen = []

    def infer(
        photos: list[Any], *, extrinsics: Any, intrinsics: Any, align_to_input_ext_scale: bool
    ) -> SimpleNamespace:
        assert align_to_input_ext_scale
        assert all(p.shape == (16, 1008, 3) for p in photos)
        assert (intrinsics[:, 0, 0] == 2).all() and (intrinsics[:, 1, 1] == 2).all()
        ids = [int(p[0, 0, 0]) for p in photos]
        assert ids == extrinsics[:, 0, 3].tolist()
        assert ids == list(range(ids[0], min(count, ids[0] + 24)))
        seen.append(ids[0])
        return SimpleNamespace(depth=np.full((len(ids), 2, 3), ids[0] + 1))

    guess_depth.predict(SimpleNamespace(inference=infer), work, 2)
    assert seen == starts
    expected = [min(starts, key=lambda s: abs(s + 11.5 - i)) + 1 for i in range(count)]
    np.testing.assert_array_equal(np.load(work / "depth.npy")[:, 0, 0], expected)
