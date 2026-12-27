"""Surfaces no photo saw take the colours around them, never the texture's fill colour."""

from __future__ import annotations

import io
import json
import struct
from typing import Any

import numpy as np
import pytest
from PIL import Image

import paint_gaps

ORANGE = (255, 127, 39)
WALL = (60, 120, 200)
SIDE = 256
N = 9
#: The texture coordinate every unseen corner shares, as gltfpack stores it (12 bits).
NOWHERE = (4000, 40)


def grid(hole: bool = True, fragment: bool = True) -> tuple[Any, Any, Any]:
    """A flat 8 x 8 wall whose middle no photo saw, and a loose triangle nobody saw either.
    Every triangle has corners of its own, as after a cut in the texture."""
    points, uvs = [], []
    for row in range(N - 1):
        for column in range(N - 1):
            a, b = (column, row), (column + 1, row)
            c, d = (column + 1, row + 1), (column, row + 1)
            unseen = hole and 2 <= row < 6 and 2 <= column < 6
            for triangle in ((a, b, c), (a, c, d)):
                for x, y in triangle:
                    points.append((x * 100, y * 100, 0))
                    # The photo fills the atlas's left half.
                    uvs.append(
                        NOWHERE if unseen else (100 + x * 200, 200 + y * 400),
                    )
    if fragment:
        points += [(5000, 0, 0), (5100, 0, 0), (5000, 100, 0)]
        uvs += [NOWHERE] * 3
    return np.array(points, "<i2"), np.array(uvs, "<u2"), np.arange(len(points), dtype="<u4")


def pack(points: Any, uvs: Any, faces: Any, full: bool = False) -> bytes:
    """What gltfpack writes: quantized rows with a stride, the scale on the node."""
    page = np.full((SIDE, SIDE, 3), WALL if full else ORANGE, np.uint8)
    page[8:248, 4:112] = WALL  # 2 px and more around what the triangles use
    picture = io.BytesIO()
    Image.fromarray(page).save(picture, "JPEG", quality=95)
    padded = np.zeros((len(points), 4), "<i2")
    padded[:, :3] = points
    parts = [padded.tobytes(), uvs.tobytes(), faces.tobytes(), picture.getvalue()]
    blob, views = b"", []
    for part, extra in zip(parts, ({"byteStride": 8}, {"byteStride": 4}, {}, {}), strict=True):
        views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(part), **extra})
        blob += part + b"\0" * (-len(part) % 4)
    document = {
        "asset": {"version": "2.0"},
        "extensionsUsed": ["KHR_mesh_quantization", "KHR_texture_transform"],
        "buffers": [{"byteLength": len(blob)}],
        "bufferViews": views,
        "accessors": [
            {"bufferView": 0, "componentType": 5122, "count": len(points), "type": "VEC3"},
            {
                "bufferView": 1,
                "componentType": 5123,
                "count": len(points),
                "type": "VEC2",
            },
            {"bufferView": 2, "componentType": 5125, "count": len(faces), "type": "SCALAR"},
        ],
        "images": [{"bufferView": 3, "mimeType": "image/jpeg"}],
        "textures": [{"source": 0}],
        "materials": [
            {
                "pbrMetallicRoughness": {
                    "baseColorTexture": {
                        "index": 0,
                        "extensions": {"KHR_texture_transform": {"scale": [1 / 4095, 1 / 4095]}},
                    }
                }
            }
        ],
        "meshes": [
            {
                "primitives": [
                    {
                        "attributes": {"POSITION": 0, "TEXCOORD_0": 1},
                        "indices": 2,
                        "material": 0,
                    }
                ]
            }
        ],
        "nodes": [{"mesh": 0, "scale": [0.01, 0.01, 0.01], "translation": [1, 2, 3]}],
    }
    text = json.dumps(document).encode()
    text += b" " * (-len(text) % 4)
    head = struct.pack("<4sII", b"glTF", 2, 28 + len(text) + len(blob))
    chunks = struct.pack("<I4s", len(text), b"JSON") + text
    return head + chunks + struct.pack("<I4s", len(blob), b"BIN\0") + blob


def seen(data: bytes) -> tuple[Any, Any]:
    """(corner positions, the sRGB each triangle's middle is drawn in), as a viewer would."""
    glb = paint_gaps._Glb(data)
    (part,) = paint_gaps._parts(glb)
    image = glb.document["images"][part.image]
    with Image.open(io.BytesIO(glb.views[image["bufferView"]])) as picture:
        page = np.asarray(picture.convert("RGB")).astype(np.float64)
    at = (part.uv[part.faces].mean(1) * SIDE).astype(int)
    colour = paint_gaps._linear(page[at[:, 1], at[:, 0]])
    if "COLOR_0" in part.primitive["attributes"]:
        tint = glb.values(part.primitive["attributes"]["COLOR_0"])[:, :3]
        colour = colour * tint[part.faces].mean(1)
    srgb = np.where(colour <= 0.0031308, colour * 12.92, 1.055 * colour ** (1 / 2.4) - 0.055)
    return part.points[part.faces], srgb * 255


def test_unseen_surfaces_take_the_colours_around_them() -> None:
    source = pack(*grid())
    _, before = seen(source)
    assert (np.abs(before - ORANGE).max(1) < 12).sum() == 33
    painted, done = paint_gaps.paint(source)
    assert done == {"painted": 32, "dropped": 1}
    points, colours = seen(painted)
    # The wall is whole and where it was; only the loose piece is gone.
    assert len(points) == 128
    assert points.min((0, 1)).tolist() == pytest.approx([1, 2, 3])
    assert points.max((0, 1)).tolist() == pytest.approx([9, 10, 3])
    assert np.abs(colours - WALL).max() < 12


def test_unused_texture_takes_the_nearest_photo_colour() -> None:
    painted, _ = paint_gaps.paint(pack(*grid(hole=False, fragment=False)))
    glb = paint_gaps._Glb(painted)
    view = glb.document["images"][0]["bufferView"]
    with Image.open(io.BytesIO(glb.views[view])) as picture:
        page = np.asarray(picture.convert("RGB")).astype(int)
    white = (page > 200).all(2)
    # Everything but the one white spot, and its compressed edge.
    assert white.sum() <= (paint_gaps.SPOT + 2) ** 2
    assert np.abs(page[~white] - WALL).max() < 60


def test_painting_twice_changes_nothing() -> None:
    painted, _ = paint_gaps.paint(pack(*grid()))
    again, done = paint_gaps.paint(painted)
    assert again == painted and done == {"painted": 0, "dropped": 0}


def test_an_atlas_with_no_room_drops_the_unseen_surface() -> None:
    points, uvs, faces = grid()
    # The seen triangles now span the whole atlas.
    unseen = (uvs == NOWHERE).all(1)
    whole = np.array([(0, 0), (4095, 0), (4095, 4095), (0, 0), (4095, 4095), (0, 4095)], "<u2")
    uvs[~unseen] = np.resize(whole, (int((~unseen).sum()), 2))
    painted, done = paint_gaps.paint(pack(points, uvs, faces, full=True))
    assert done == {"painted": 0, "dropped": 33}
    assert len(seen(painted)[0]) == 96


def test_a_model_without_a_texture_is_left_alone() -> None:
    text = json.dumps({"asset": {"version": "2.0"}, "nodes": []}).encode()
    text += b" " * (-len(text) % 4)
    data = struct.pack("<4sIII4s", b"glTF", 2, 20 + len(text), len(text), b"JSON") + text
    assert paint_gaps.paint(data) == (data, {"painted": 0, "dropped": 0})
