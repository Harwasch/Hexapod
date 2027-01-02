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
from scripts.make_blocks_room import build, panels


@pytest.fixture(scope="module")
def room() -> bytes:
    return build(density=1.5, step=0.08, page=1024)


@pytest.fixture
def plain(monkeypatch: pytest.MonkeyPatch) -> Settings:
    """Blocks as handed to gltfpack, which these tests do without: nothing is simplified."""
    monkeypatch.setattr(detail_blocks, "_gltfpack", lambda raw, settings, flags: raw)
    return Settings(texture=400, triangles=6000, pictures="jpeg")


@pytest.fixture(scope="module")
def cut_room(room: bytes, tmp_path_factory: pytest.TempPathFactory) -> tuple[dict[str, Any], Path]:
    """The room in blocks as `plain` makes them, once for every test that only looks."""
    folder = tmp_path_factory.mktemp("blocks")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(detail_blocks, "_gltfpack", lambda raw, settings, flags: raw)
        return detail_blocks.cut(room, folder, Settings(400, 6000, "jpeg")), folder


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
    room: bytes, cut_room: tuple[dict[str, Any], Path]
) -> None:
    tileset, folder = cut_room
    model = detail_blocks.read(room)
    want: dict[tuple[int, ...], Any] = {}
    for number, page in enumerate(model.pages):
        want |= _colors(model.points, model.faces[model.page == number], model.uv, page)
    got: dict[tuple[int, ...], Any] = {}
    total = 0
    for tile in leaves(tileset):
        points, faces, uv, page = parts(folder / tile["content"]["uri"])
        total += len(faces)
        got |= _colors(points, faces, uv, page)
    assert total == len(model.faces) == tileset["asset"]["extras"]["sourceTriangles"]
    shared = want.keys() & got.keys()
    assert len(shared) > 0.95 * len(want)  # The rest rounds to the neighbouring half millimetre.
    wrong = [np.abs(want[key] - got[key]).max() for key in shared]
    # JPEG twice over on grainy paint. A shifted or flipped picture is off by far more.
    assert np.median(wrong) < 12


def test_tree_gets_sharper_and_boxes_are_z_up(cut_room: tuple[dict[str, Any], Path]) -> None:
    tileset, folder = cut_room
    assert json.loads((folder / "tileset.json").read_text()) == tileset
    assert tileset["root"]["children"]
    for tile in detail_blocks.walk(tileset["root"]):
        extras = tile["content"]["extras"]
        path = folder / tile["content"]["uri"]
        assert extras["bytes"] == path.stat().st_size
        (width, height, _), *_ = extras["textures"]
        assert max(width, height) <= 400 and width % 4 == height % 4 == 0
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


def test_a_patch_is_surrounded_by_its_own_edge() -> None:
    """Beside another patch too, so smaller picture sizes never mix the two."""
    page = np.zeros((40, 80, 3), np.uint8)
    page[4:34, 4:34], page[4:34, 44:74] = (250, 120, 0), (0, 60, 240)
    page[4:34, 4] = (10, 10, 10)
    square = np.array([[0, 0], [1, 0], [1, 1], [0, 1]], float)
    uv = np.concatenate([square * 30 + [4, 4], square * 30 + [44, 4]]) / [80, 40]
    points = np.concatenate([np.c_[square, np.zeros(4)], np.c_[square + 2, np.zeros(4)]])
    faces = np.array([[0, 1, 2], [0, 2, 3], [4, 5, 6], [4, 6, 7]])
    model = detail_blocks.Model(points, uv, faces, np.zeros(4, int), [page], np.ones((8, 3)))
    items = detail_blocks.patches(model, np.arange(4))
    packed = detail_blocks.pack(detail_blocks._spans(items), 256)
    assert packed is not None
    image, _ = detail_blocks.picture(model, items, packed)
    assert packed.gutter == 8
    for item, (x, y) in zip(items, packed.at, strict=True):
        assert (x - 8) % 4 == (y - 8) % 4 == 0
        left, top, right, bottom = item.box
        around = image[y - 8 : y + bottom - top + 8, x - 8 : x + right - left + 8]
        want = np.pad(page[top:bottom, left:right], ((8, 8), (8, 8), (0, 0)), "edge")
        assert (around == want).all()


def test_coarse_blocks_take_their_color_from_the_surface_they_stand_for(
    cut_room: tuple[dict[str, Any], Path],
) -> None:
    tileset, folder = cut_room
    want = np.array([color for *_, color in panels()], float)
    corners = [np.array(c, float) for c, *_ in panels()]
    sides = [(np.array(a, float), np.array(b, float)) for _, a, b, _ in panels()]
    points, faces, uv, page = parts(folder / tileset["root"]["content"]["uri"])
    at = (uv[faces].mean(1) * [page.shape[1], page.shape[0]]).astype(int)
    got = page[at[:, 1], at[:, 0]].astype(float)
    middle = points[faces].mean(1)
    for color, corner, (a, b) in zip(want[:6], corners, sides, strict=False):
        out = np.cross(a, b) / np.linalg.norm(np.cross(a, b))
        u, v = ((middle - corner) @ side / (side @ side) for side in (a, b))
        # The six large sides of the room, away from corners and furniture.
        mine = (np.abs((middle - corner) @ out) < 0.01) & (u > 0.1) & (u < 0.9) & (v > 0.6)
        mine &= v < 0.9
        assert mine.sum() > 20
        assert np.abs(np.median(got[mine], axis=0) - color).max() < 12


def _dyed(room: bytes) -> bytes:
    """The room with its floor colored by `COLOR_0` over a white spot, as `paint_gaps` does."""
    glb = paint_gaps._Glb(room)
    (first, *_) = glb.document["meshes"][0]["primitives"]
    points = glb.rows(first["attributes"]["POSITION"])
    floor = points[:, 1] < 0.02
    uv = glb.rows(first["attributes"]["TEXCOORD_0"])
    spot = glb.document["images"][0]["bufferView"]
    with Image.open(io.BytesIO(glb.views[spot])) as picture:
        page = np.array(picture)
    page[-16:, -16:] = 255
    store = io.BytesIO()
    Image.fromarray(page).save(store, "PNG")
    glb.views[spot] = store.getvalue()
    glb.document["images"][0]["mimeType"] = "image/png"
    uv[floor] = 1 - 8 / len(page)
    glb.write_rows(first["attributes"]["TEXCOORD_0"], uv)
    tint = np.full((len(points), 4), 65535, "<u2")
    tint[floor, :3] = (6554, 19661, 655)  # Linear 0.1, 0.3, 0.01: sRGB 89, 149, 25.
    for primitive in glb.document["meshes"][0]["primitives"]:
        primitive["attributes"] = first["attributes"]
    first["attributes"]["COLOR_0"] = glb.add(
        tint.tobytes(), componentType=5123, normalized=True, count=len(tint), type="VEC4"
    )
    return glb.pack()


def test_what_no_photo_saw_keeps_its_color_at_every_level(
    room: bytes, plain: Settings, tmp_path: Path
) -> None:
    """It is a color on the points over a white spot: without it the floor turns white."""
    tileset = detail_blocks.cut(_dyed(room), tmp_path, plain)
    checked = 0
    for tile in detail_blocks.walk(tileset["root"]):
        glb = paint_gaps._Glb((tmp_path / tile["content"]["uri"]).read_bytes())
        (part,) = paint_gaps._parts(glb)
        floor = (part.points[part.faces][..., 1] < 0.005).all(1)
        if floor.sum() < 50:
            continue
        page = paint_gaps._page(glb, part.image)
        at = (part.uv[part.faces[floor]].mean(1) * page.shape[1::-1]).astype(int)
        shown = paint_gaps._linear(page[at[:, 1], at[:, 0]].astype(float))
        color = part.primitive["attributes"].get("COLOR_0")
        assert (color is None) == ("children" in tile)
        if color is not None:
            shown = shown * glb.values(color)[part.faces[floor]].mean(1)[:, :3]
        off = np.abs(detail_blocks._srgb(np.median(shown, axis=0)) - [89, 149, 25])
        assert off.max() < 8
        checked += 1
    assert checked > 3


def test_point_colors_count_as_the_phone_holds_them() -> None:
    """It refuses a block that unpacks larger than its `gpuBytes`."""
    points, faces = np.eye(3), np.array([[0, 1, 2]])
    bare = detail_blocks.write_glb(points, faces, points[:, :2])
    dyed = detail_blocks.write_glb(points, faces, points[:, :2], tint=points)
    assert detail_blocks.counts(dyed)[1] - detail_blocks.counts(bare)[1] == 3 * 16


def test_a_patch_smaller_than_a_pixel_is_not_black() -> None:
    page = np.full((64, 64, 3), 200, np.uint8)
    points = np.array([[0, 0, 0], [0.001, 0, 0], [0, 0.001, 0]], float)
    uv = np.array([[10.0, 10], [10.2, 10], [10, 10.2]]) / 64
    faces = np.array([[0, 1, 2]])
    model = detail_blocks.Model(points, uv, faces, np.zeros(1, int), [page], np.ones((3, 3)))
    items = detail_blocks.patches(model, np.arange(1))
    packed = detail_blocks.pack(detail_blocks._spans(items), 64)
    assert packed is not None
    assert (detail_blocks.picture(model, items, packed)[0] == 200).all()
    image, *_ = detail_blocks.repaint(model, np.arange(1), (points, faces), 64)
    assert (image == 200).all()


def test_huge_triangles_keep_their_sharpness_in_small_pictures(
    plain: Settings, tmp_path: Path
) -> None:
    """A filled hole is a few of them, and a phone stalls on a large picture."""
    square = np.array([[0, 0], [1, 0], [1, 1], [0, 1]], float)
    store = io.BytesIO()
    Image.fromarray(np.full((1500, 1500, 3), 90, np.uint8)).save(store, "PNG")
    data = detail_blocks.write_glb(
        np.c_[square * 3, np.zeros(4)], np.array([[0, 1, 2], [0, 2, 3]]), square, store.getvalue()
    )
    tileset = detail_blocks.cut(data, tmp_path, plain)
    area = 0.0
    for tile in detail_blocks.walk(tileset["root"]):
        assert max(tile["content"]["extras"]["textures"][0][:2]) <= plain.texture
    for tile in leaves(tileset):
        assert tile["content"]["extras"]["pxPerCm"] == pytest.approx(5)
        points, faces, _, _ = parts(tmp_path / tile["content"]["uri"])
        area += float(detail_blocks._area(points[faces]).sum())
    assert area == pytest.approx(9)
    assert len(leaves(tileset)) <= 64  # Divided by four, three times.


@pytest.mark.skipif(shutil.which("gltfpack") is None, reason="needs gltfpack 1.3")
def test_triangles_without_area_make_no_empty_block(tmp_path: Path) -> None:
    """A finished model has some hundred of them; eight on their own stopped a real build."""
    points: list[list[float]] = []
    faces: list[list[int]] = []
    uv: list[Any] = []
    page = np.full((600, 600, 3), 90, np.uint8)
    square = np.array([[0, 0], [1, 0], [1, 1], [0, 1]], float)
    for corner in ((0, 0), (9, 0), (0, 9)):
        faces += [[len(points) + i for i in t] for t in ([0, 1, 2], [0, 2, 3])]
        points += [[*(spot + corner), 0] for spot in square]
        uv += list(square)
    for i in range(8):  # Alone in the fourth quarter: a line, and a point.
        faces.append([len(points), len(points) + 1, len(points) + 2])
        points += [[9, 9, 0], [9 + i / 8, 9, 0], [9 + i / 4, 9, 0]]
        uv += [[0, 0], [0.5, 0], [0, 0.5]]
    store = io.BytesIO()
    Image.fromarray(page).save(store, "PNG")
    data = detail_blocks.write_glb(
        np.array(points), np.array(faces), np.array(uv), store.getvalue()
    )
    tileset = detail_blocks.cut(data, tmp_path, Settings(400, 6000, "jpeg", workers=2))
    counted = [tile["content"]["extras"]["triangles"] for tile in leaves(tileset)]
    assert min(counted) > 0


@pytest.mark.parametrize("limit", [5, 9, 16, 40])
def test_splitting_opens_no_gap(limit: float) -> None:
    """Triangles of very different sizes side by side, the paint cut between some of them."""
    rng = np.random.default_rng(3)
    grid = np.array([[x, y] for x in (0, 1, 2, 30, 64) for y in (0, 5, 6, 40, 64)], float)
    cells = [
        (i * 5 + j, i * 5 + j + 5, i * 5 + j + 6, i * 5 + j + 1) for i in range(4) for j in range(4)
    ]
    faces = np.array([t for a, b, c, d in cells for t in ([a, b, c], [a, c, d])])
    faces = np.stack([np.roll(t, k) for t, k in zip(faces, rng.integers(0, 3, 32), strict=True)])
    points = np.c_[grid / 64, np.sin(grid[:, 0])]
    points = np.rint(points / detail_blocks.GRID) * detail_blocks.GRID
    twice = np.concatenate([points, points])
    faces[::3] += len(points)
    page = np.zeros((64, 64, 3), np.uint8)
    model = detail_blocks.Model(
        twice, np.concatenate([grid, grid]) / 64, faces, np.zeros(32, int), [page], twice * 0 + 1
    )
    split = detail_blocks.split_large(model, limit)
    every = np.arange(len(split.faces))
    corners = detail_blocks._pixels(split, every)
    assert np.linalg.norm(corners - np.roll(corners, 1, axis=1), axis=2).max() <= limit
    assert detail_blocks._area(corners).sum() == pytest.approx(64 * 64)
    before = _outline(model.points, model.faces)
    for x, y, _ in _outline(split.points, split.faces) - before:
        assert x in (0, 1) or y in (0, 1)
    a, b = (
        np.cross(c[:, 1] - c[:, 0], c[:, 2] - c[:, 0])[:, 2]
        for c in (model.points[model.faces], split.points[split.faces])
    )
    assert (a > 0).all() and (b > 0).all()


def test_many_tiny_patches_still_give_a_light_first_block(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A real scan has tens of thousands. Their seams must not hold on to triangles or room."""
    monkeypatch.setattr(detail_blocks, "_gltfpack", lambda raw, settings, flags: raw)
    scan = build(density=1, step=0.15, page=1024, patch=0.15)
    model = detail_blocks.read(scan)
    every = np.arange(len(model.faces))
    small = detail_blocks.pack(detail_blocks._spans(detail_blocks.patches(model, every)), 256)
    settings = Settings(texture=256, pictures="jpeg")
    surface = detail_blocks.simplify(model.points, model.faces, 0.01, False, settings)
    _, label = detail_blocks.charts(*surface)
    assert label.max() < 0.05 * len(detail_blocks.patches(model, every))
    image, *_, pixel = detail_blocks.repaint(model, every, surface, 256)
    assert max(image.shape) <= 256
    assert small is None  # The patches as painted do not fit at all.
    assert 0.01 / pixel > 0.15


def _outline(points: Any, faces: Any) -> set[tuple[float, ...]]:
    """Points on edges that one triangle uses, exactly as stored."""
    used, spot = np.unique(points, axis=0, return_inverse=True)
    edges = np.sort(spot.ravel()[faces][:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2), axis=1)
    edges = edges[edges[:, 0] != edges[:, 1]]
    edges, count = np.unique(edges, axis=0, return_counts=True)
    return {tuple(p) for p in used[np.unique(edges[count == 1])].tolist()}


@pytest.mark.skipif(shutil.which("gltfpack") is None, reason="needs gltfpack 1.3")
def test_coarse_blocks_share_their_outline_points_exactly(
    room: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A hair's difference shows as dark dots on a wall. Compression keeps every bit."""
    monkeypatch.setattr(detail_blocks, "_compress", lambda settings: ["-noq"])
    settings = Settings(texture=400, triangles=6000, pictures="jpeg")
    tileset = detail_blocks.cut(room, tmp_path, settings)
    source = {tuple(p) for p in detail_blocks.read(room).points.tolist()}
    for tile in detail_blocks.walk(tileset["root"])[1:]:  # The root has no neighbours.
        points, faces, _, _ = parts(tmp_path / tile["content"]["uri"])
        outline = _outline(points, faces)
        assert outline <= source
        if "children" in tile:
            finer: set[tuple[float, ...]] = set()
            for child in tile["children"]:
                more, some, _, _ = parts(tmp_path / child["content"]["uri"])
                finer |= _outline(more, some)
            assert outline <= finer
    assert tileset["root"]["content"]["extras"]["triangles"] < 0.5 * len(source)


def test_pictures_are_named_for_what_they_are(cut_room: tuple[dict[str, Any], Path]) -> None:
    _, folder = cut_room
    glb = paint_gaps._Glb((folder / "b.glb").read_bytes())
    (image,) = glb.document["images"]
    with Image.open(io.BytesIO(glb.views[image["bufferView"]])) as picture:
        assert (image["mimeType"], picture.format) == ("image/jpeg", "JPEG")
