"""Detail blocks: nothing lost, color in place, borders shared between levels."""

from __future__ import annotations

import io
import json
import shutil
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import Image

import detail_blocks
import paint_gaps
from detail_blocks import Settings
from scripts.make_blocks_room import build


@pytest.fixture(scope="module")
def room() -> bytes:
    return build(density=1.5, step=0.08, page=1024)


@pytest.fixture
def plain(monkeypatch: pytest.MonkeyPatch) -> Settings:
    """Blocks as handed to gltfpack, which these tests do without."""
    monkeypatch.setattr(detail_blocks, "_gltfpack", lambda raw, settings, error: raw)
    return Settings(texture=256, triangles=3000, pictures="jpeg")


def parts(path: Path) -> tuple[Any, Any, Any, Any]:
    glb = paint_gaps._Glb(path.read_bytes())
    (part,) = paint_gaps._parts(glb)
    return part.points, part.faces, part.uv, paint_gaps._page(glb, part.image)


def leaves(tileset: dict[str, Any]) -> list[dict[str, Any]]:
    return [t for t in detail_blocks.walk(tileset["root"]) if "children" not in t]


def _colors(points: Any, faces: Any, uv: Any, page: Any) -> dict[tuple[int, ...], Any]:
    at = (uv[faces].mean(1) * [page.shape[1], page.shape[0]]).astype(int)
    middles = np.rint(points[faces].mean(1) * 2000).astype(int)
    return {
        tuple(m.tolist()): page[y, x].astype(int) for m, (x, y) in zip(middles, at, strict=True)
    }


def test_leaves_hold_every_triangle_once_with_its_own_color(
    room: bytes, plain: Settings, tmp_path: Path
) -> None:
    tileset = detail_blocks.cut(room, tmp_path, plain)
    model = detail_blocks.read(room)
    want: dict[tuple[int, ...], Any] = {}
    for number, page in enumerate(model.pages):
        want |= _colors(model.points, model.faces[model.page == number], model.uv, page)
    got: dict[tuple[int, ...], Any] = {}
    total = 0
    for tile in leaves(tileset):
        points, faces, uv, page = parts(tmp_path / tile["content"]["uri"])
        total += len(faces)
        got |= _colors(points, faces, uv, page)
    assert total == len(model.faces) == tileset["asset"]["extras"]["sourceTriangles"]
    shared = want.keys() & got.keys()
    assert len(shared) > 0.95 * len(want)  # The rest rounds to the neighbouring half millimetre.
    wrong = [np.abs(want[key] - got[key]).max() for key in shared]
    # JPEG twice over on grainy paint. A shifted or flipped picture is off by far more.
    assert np.median(wrong) < 12


def test_tree_gets_sharper_and_boxes_are_z_up(room: bytes, plain: Settings, tmp_path: Path) -> None:
    tileset = detail_blocks.cut(room, tmp_path, plain)
    assert json.loads((tmp_path / "tileset.json").read_text()) == tileset
    assert tileset["root"]["children"]
    for tile in detail_blocks.walk(tileset["root"]):
        extras = tile["content"]["extras"]
        path = tmp_path / tile["content"]["uri"]
        assert extras["bytes"] == path.stat().st_size
        (width, height, _), *_ = extras["textures"]
        assert max(width, height) <= 256 and width % 4 == height % 4 == 0
        points, _, _, page = parts(path)
        assert page.shape[:2] == (height, width)
        box = np.array(tile["boundingVolume"]["box"])
        turned = np.stack([points[:, 0], -points[:, 2], points[:, 1]], 1)
        assert (np.abs(turned - box[:3]) <= box[[3, 7, 11]] + 1e-3).all()
        for child in tile.get("children", []):
            assert child["geometricError"] <= tile["geometricError"]
            assert child["content"]["extras"]["pxPerCm"] > extras["pxPerCm"]


def test_gaps_between_patches_take_the_color_beside_them() -> None:
    color, weight = np.zeros((9, 13, 3)), np.zeros((9, 13))
    color[2:4, 3:5], weight[2:4, 3:5] = 0.5 * 80, 0.5
    filled = detail_blocks._filled(color, weight)
    assert np.allclose(filled, 80)


def test_a_full_folder_is_left_alone(room: bytes, plain: Settings, tmp_path: Path) -> None:
    (tmp_path / "mine.txt").write_text("keep")
    with pytest.raises(ValueError, match="not empty"):
        detail_blocks.cut(room, tmp_path, plain)


def _outline(points: Any, faces: Any) -> Any:
    """Edges one triangle uses, by position."""
    _, spot = np.unique(np.rint(points * 1e4).astype(int), axis=0, return_inverse=True)
    edges = np.sort(spot.ravel()[faces][:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2), axis=1)
    edges, which, count = np.unique(edges, axis=0, return_index=True, return_counts=True)
    raw = faces[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2)[which[count == 1]]
    return points[raw]


@pytest.mark.skipif(shutil.which("gltfpack") is None, reason="needs gltfpack 1.3")
def test_coarse_blocks_keep_the_outline_of_the_full_surface(room: bytes, tmp_path: Path) -> None:
    settings = Settings(texture=256, triangles=3000, pictures="jpeg")
    # gltfpack's compressed geometry needs its own reader, so look at the plain numbers.
    original = detail_blocks._command
    try:
        detail_blocks._command = lambda *a: [c for c in original(*a) if c != "-c"]
        tileset = detail_blocks.cut(room, tmp_path, settings)
    finally:
        detail_blocks._command = original
    model = detail_blocks.read(room)
    source = {tuple(p) for p in np.rint(model.points * 500).astype(int).tolist()}
    near = [np.array(d) for d in np.ndindex(3, 3, 3)]
    for tile in detail_blocks.walk(tileset["root"])[1:]:
        points, faces, _, _ = parts(tmp_path / tile["content"]["uri"])
        for point in np.rint(_outline(points, faces).reshape(-1, 3) * 500).astype(int):
            assert any(tuple((point + d - 1).tolist()) in source for d in near)
    top = detail_blocks.walk(tileset["root"])
    assert top[0]["content"]["extras"]["triangles"] < 0.5 * len(model.faces)


def test_pictures_are_named_for_what_they_are(room: bytes, plain: Settings, tmp_path: Path) -> None:
    detail_blocks.cut(room, tmp_path, plain)
    glb = paint_gaps._Glb((tmp_path / "b.glb").read_bytes())
    (image,) = glb.document["images"]
    with Image.open(io.BytesIO(glb.views[image["bufferView"]])) as picture:
        assert (image["mimeType"], picture.format) == ("image/jpeg", "JPEG")
