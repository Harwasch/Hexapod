"""Cut a finished textured model into detail blocks a viewer can load bit by bit.

One GLB in, a 3D Tiles 1.1 tree out (`tileset.json` plus one GLB per block). The root is the
whole place, coarse. Each block below it covers a part, sharper, down to leaves that keep
every color pixel and triangle of the source. A viewer replaces a block by its children once
they are all ready.

- A block holds whole triangles and one picture. How sharp the picture is follows from what
  fits in `texture` pixels a side; a block that cannot hold its part at full sharpness, or
  has too many triangles, gets children.
- Coarser blocks are simplified up to a shape error as large as one of their color pixels,
  then painted anew from the full model: the many small patches of a scan would leave no
  room for color. The outline of every block below the root is locked at every level, so
  neighbours of different levels share the same edges and no crack shows.
- GLBs stay in the source's frame (metres, Y up). Boxes in `tileset.json` are Z up, as
  3D Tiles requires.

Not wired into any recipe. `python detail_blocks.py model.glb out/`.
"""

from __future__ import annotations

import argparse
import dataclasses
import io
import json
import math
import os
import struct
import subprocess
import sys
import tempfile
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
from PIL import Image, ImageDraw

import paint_gaps

SCHEMA = "blocks/1"
#: The picture of one block, pixels a side.
TEXTURE = 1024
#: Triangles of a block that has children, and the most a leaf keeps.
TRIANGLES = 50_000
#: Pixels around each patch that repeat its edge, so smaller picture sizes do not mix patches.
#: The widest that takes at most `GUTTER_SHARE` of the picture, for models of many tiny patches.
GUTTERS = (8, 4, 2)
GUTTER_SHARE = 0.35
#: Patches start on this grid: compressed pictures share colors within cells of 4 x 4.
CELL = 4
#: Positions are rounded to this, in metres, in one frame for all blocks. Exact in 32 bits to
#: 2 km from the origin, so the points two blocks share stay the same point.
GRID = 2.0**-13
#: How much of a picture is patches, at best. Packing tries less until everything fits.
FILL = 0.9
JPEG_QUALITY = 90
#: A color pixel where no photo saw anything, in metres.
UNSEEN = 0.01
#: The name of the first block.
ROOT = "b"
#: A tree deeper than this has stopped getting anywhere.
DEPTH = 16

F64 = npt.NDArray[np.float64]
Ints = npt.NDArray[np.int64]
#: Points and triangles.
Surface = tuple[F64, Ints]
U8 = npt.NDArray[np.uint8]


@dataclasses.dataclass
class Model:
    points: F64
    #: Texture coordinates in 0..1 of their own page, v down.
    uv: F64
    faces: Ints
    #: The page each triangle is painted from.
    page: Ints
    pages: list[U8]
    #: Linear color each point multiplies its page by. `paint_gaps` colors what no photo saw
    #: this way, over a white spot of the page. 1 everywhere else.
    tint: F64


@dataclasses.dataclass
class Patch:
    """Connected triangles and the picture under them."""

    faces: Ints
    page: int
    #: Pixel box in the page: left, top, right, bottom.
    box: tuple[int, int, int, int]


@dataclasses.dataclass
class Packed:
    scale: float
    width: int
    height: int
    gutter: int
    #: Left and top of each patch's picture, its gutter outside.
    at: list[tuple[int, int]]


def read(data: bytes) -> Model:
    glb = paint_gaps._Glb(data)
    parts = paint_gaps._parts(glb)
    if not parts:
        raise ValueError("the model has no textured surface")
    used = sorted({p.image for p in parts})
    starts = np.cumsum([0, *(len(p.points) for p in parts)])
    points = np.concatenate([p.points for p in parts])
    tints = [p.primitive["attributes"].get("COLOR_0") for p in parts]
    return Model(
        np.rint(points / GRID) * GRID,
        np.concatenate([p.uv for p in parts]),
        np.concatenate([p.faces + start for p, start in zip(parts, starts, strict=False)]),
        np.concatenate([np.full(len(p.faces), used.index(p.image)) for p in parts]),
        [paint_gaps._page(glb, i) for i in used],
        np.concatenate(
            [
                np.ones((len(p.points), 3)) if color is None else glb.values(color)[:, :3]
                for p, color in zip(parts, tints, strict=True)
            ]
        ),
    )


def split_large(model: Model, limit: float) -> Model:
    """The same surface with no edge longer than `limit` px of its page, so that every triangle
    fits a block's picture. An edge is halved for both its triangles or for neither, at a point
    on the shared grid, so no gap opens."""
    points, uv, tint = model.points, model.uv, model.tint
    faces, page = model.faces, model.page
    for _ in range(DEPTH):
        sizes = np.array([[p.shape[1], p.shape[0]] for p in model.pages], float)
        corners = uv[faces] * sizes[page, None]
        long = np.linalg.norm(corners - np.roll(corners, -1, axis=1), axis=2) > limit
        if not long.any():
            break
        # The two triangles of an edge have their own points where the paint is cut: compare places.
        _, spot = np.unique(points, axis=0, return_inverse=True)
        ends = spot.ravel()[np.stack([faces, np.roll(faces, -1, axis=1)], 2)]
        ends.sort(axis=2)
        key = ends[..., 0] * (int(spot.max()) + 1) + ends[..., 1]
        long = np.isin(key, key[long])
        touched = long.any(1)
        old, cut, home = faces[touched], long[touched], page[touched]
        pairs = np.sort(np.stack([old, np.roll(old, -1, axis=1)], 2)[cut], axis=1)
        pairs, which = np.unique(pairs, axis=0, return_inverse=True)
        middle = np.full(old.shape, -1)
        middle[cut] = len(points) + which.ravel()
        a, b = pairs.T
        points = np.concatenate([points, np.rint((points[a] + points[b]) / 2 / GRID) * GRID])
        uv = np.concatenate([uv, (uv[a] + uv[b]) / 2])
        tint = np.concatenate([tint, (tint[a] + tint[b]) / 2])
        new, homes = [], []
        for corner, half, at in zip(old.tolist(), middle.tolist(), home.tolist(), strict=True):
            for triangle in _halved(corner, half):
                new.append(triangle)
                homes.append(at)
        faces = np.concatenate([faces[~touched], np.array(new, np.int64)])
        page = np.concatenate([page[~touched], np.array(homes, np.int64)])
    return Model(points, uv, faces, page, model.pages, tint)


def without_slivers(model: Model) -> Model:
    """Without the triangles that have no area: nobody sees them, gltfpack leaves them out, and
    a few of them on their own would make a block of nothing."""
    a, b, c = np.moveaxis(model.points[model.faces], 1, 0)
    seen = np.cross(b - a, c - a).any(axis=1)
    if not seen.any():
        raise ValueError("the model has no surface")
    return dataclasses.replace(model, faces=model.faces[seen], page=model.page[seen])


def _halved(corner: list[int], half: list[int]) -> list[list[int]]:
    """A triangle with the middles of its sides 0-1, 1-2 and 2-0 where they are halved, else -1."""
    cuts = [i for i in range(3) if half[i] >= 0]
    if len(cuts) == 3:
        (a, b, c), (p, q, r) = corner, half
        return [[a, p, r], [p, b, q], [r, q, c], [p, q, r]]
    # Turned so that side 0-1 is halved and, of two, side 1-2 is the other.
    turn = cuts[0] if len(cuts) == 1 or cuts == [0, 1] or cuts == [1, 2] else 2
    a, b, c = (corner[(i + turn) % 3] for i in range(3))
    p, q = half[turn], half[(turn + 1) % 3]
    if q < 0:
        return [[a, p, c], [p, b, c]]
    return [[a, p, c], [p, b, q], [p, q, c]]


def _grain(model: Model, faces: Ints) -> float:
    """The size of a source pixel on this surface, in metres, where photos painted it."""
    area, paint = _area(model.points[model.faces[faces]]), _area(_pixels(model, faces))
    seen = paint > 1e-3
    return math.sqrt(float(area[seen].sum() / paint[seen].sum())) if seen.any() else UNSEEN


def _pixels(model: Model, faces: Ints) -> F64:
    """Corners of `faces` in pixels of their page."""
    sizes = np.array([[p.shape[1], p.shape[0]] for p in model.pages], float)
    return np.asarray(model.uv[model.faces[faces]] * sizes[model.page[faces], None])


def _area(corners: F64) -> F64:
    a, b = corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0]
    if corners.shape[2] == 2:
        return np.asarray(np.abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]) / 2)
    return np.asarray(np.linalg.norm(np.cross(a, b), axis=1) / 2)


def _connected(faces: Ints) -> Ints:
    """A label per triangle, the same for triangles that share vertices."""
    _, flat = np.unique(faces, return_inverse=True)
    local = flat.reshape(-1, 3)
    label = np.arange(int(local.max()) + 1)
    while True:
        least = label[local].min(1)
        new = label.copy()
        for corner in range(3):
            np.minimum.at(new, local[:, corner], least)
        new = new[new]
        if (new == label).all():
            return np.asarray(np.unique(label[local[:, 0]], return_inverse=True)[1].ravel())
        label = new


def patches(model: Model, faces: Ints) -> list[Patch]:
    label = _connected(model.faces[faces])
    corners = _pixels(model, faces)
    low, high = corners.min(1), corners.max(1)
    count = int(label.max()) + 1
    least, most = np.full((count, 2), np.inf), np.full((count, 2), -np.inf)
    np.minimum.at(least, label, low)
    np.maximum.at(most, label, high)
    order = np.argsort(label, kind="stable")
    groups = np.split(faces[order], np.flatnonzero(np.diff(label[order])) + 1)
    out = []
    for index, group in enumerate(groups):
        page = int(model.page[group[0]])
        height, width = model.pages[page].shape[:2]
        left, top = (
            min(max(math.floor(v), 0), s - 1)
            for v, s in zip(least[index], (width, height), strict=True)
        )
        right, bottom = (
            min(max(math.ceil(v), a + 1), s)
            for v, a, s in zip(most[index], (left, top), (width, height), strict=True)
        )
        out.append(Patch(group, page, (left, top, right, bottom)))
    return out


def _sizes(spans: F64, scale: float) -> Ints:
    return np.asarray(np.maximum(np.ceil(spans * scale - 1e-9), 1).astype(np.int64))


def _spans(items: list[Patch]) -> F64:
    return np.array([[p.box[2] - p.box[0], p.box[3] - p.box[1]] for p in items], float)


def _room(sizes: Ints, gutter: int) -> Ints:
    """What each patch takes with its gutter, in whole cells."""
    return np.asarray(-(-(sizes + 2 * gutter) // CELL) * CELL)


def _shelves(room: Ints, width: int) -> tuple[list[tuple[int, int]], int]:
    """Rows of boxes, tallest first. Returns positions and the height used."""
    at = [(0, 0)] * len(room)
    x = y = row = 0
    for index in np.lexsort((-room[:, 0], -room[:, 1])):
        w, h = (int(v) for v in room[index])
        if x + w > width:
            x, y, row = 0, y + row, 0
        at[index] = (x, y)
        x, row = x + w, max(row, h)
    return at, y + row


def pack(spans: F64, limit: int) -> Packed | None:
    """The sharpest picture of at most `limit` px a side that holds patches of these sizes."""
    best = None
    for gutter in GUTTERS:
        packed = _packed(spans, limit, gutter)
        if packed is None:
            continue
        best = packed
        sizes = _sizes(spans, packed.scale)
        lost = 1 - float(sizes.prod(1).sum()) / float(_room(sizes, gutter).prod(1).sum())
        # At full sharpness the gutter costs memory, not sharpness.
        if lost <= GUTTER_SHARE or packed.scale >= 1:
            break
    return best


def _packed(spans: F64, limit: int, gutter: int) -> Packed | None:
    room = _room(_sizes(spans, 1.0), gutter)
    scale = min(1.0, limit * math.sqrt(FILL / float(room.prod(1).sum())))
    while scale > 1e-3:
        room = _room(_sizes(spans, scale), gutter)
        if int(room.max()) <= limit:
            # As narrow as the content asks, so a small part does not carry an empty picture.
            need = math.sqrt(float(room.prod(1).sum()) / FILL)
            width = min(limit, max(int(room[:, 0].max()), math.ceil(need / CELL) * CELL))
            for wide in (width, limit):
                at, height = _shelves(room, wide)
                if height <= limit:
                    spots = [(x + gutter, y + gutter) for x, y in at]
                    return Packed(scale, wide, height, gutter, spots)
        scale *= 0.96
    return None


def _shrunk(rows: F64, size: tuple[int, int]) -> F64:
    if rows.shape[1::-1] == size:
        return rows
    layers = [
        np.asarray(
            Image.fromarray(rows[..., i].astype(np.float32)).resize(size, Image.Resampling.BOX)
        )
        for i in range(rows.shape[2])
    ]
    return np.stack(layers, 2).astype(np.float64)


def _filled(color: F64, weight: F64) -> F64:
    """Color everywhere: empty pixels take the average of the nearest painted ones."""
    if min(weight.shape) < 2 or (weight > 0).all():
        safe = np.maximum(weight, 1e-9)[..., None]
        return np.asarray(np.where(weight[..., None] > 0, color / safe, 0))
    height, width = weight.shape
    pad = ((0, height % 2), (0, width % 2))
    many = np.pad(color, (*pad, (0, 0)))
    some = np.pad(weight, pad)
    shape = (some.shape[0] // 2, 2, some.shape[1] // 2, 2)
    small = _filled(many.reshape(*shape, 3).mean((1, 3)), some.reshape(shape).mean((1, 3)))
    grown = small.repeat(2, 0).repeat(2, 1)[:height, :width]
    safe = np.maximum(weight, 1e-9)[..., None]
    return np.asarray(np.where(weight[..., None] > 0, color / safe, grown))


class _Canvas:
    def __init__(self, packed: Packed) -> None:
        self.gutter = packed.gutter
        self.color = np.zeros((packed.height, packed.width, 3))
        self.weight = np.zeros((packed.height, packed.width))

    def lay(self, color: F64, weight: F64, x: int, y: int) -> None:
        """One patch, filled from itself alone, its edge repeated to the end of its last cell."""
        if not (weight > 1e-6).any():
            return
        h, w = weight.shape
        g = self.gutter
        own = _filled(color, np.where(weight > 1e-6, weight, 0))
        wide, tall = _room(np.array([w, h]), g).tolist()
        own = np.pad(own, ((g, tall - h - g), (g, wide - w - g), (0, 0)), "edge")
        self.color[y - g : y - g + tall, x - g : x - g + wide] = own
        self.weight[y - g : y - g + tall, x - g : x - g + wide] = 1

    def picture(self) -> U8:
        full = _filled(self.color, self.weight)
        return np.clip(np.rint(full), 0, 255).astype(np.uint8)


def picture(model: Model, items: list[Patch], packed: Packed) -> tuple[U8, list[F64]]:
    """The block's picture, and per patch the texture coordinates of its triangles."""
    canvas = _Canvas(packed)
    sizes = _sizes(_spans(items), packed.scale)
    coordinates = []
    for item, (w, h), (x, y) in zip(items, sizes.tolist(), packed.at, strict=True):
        left, top, right, bottom = item.box
        corners = _pixels(model, item.faces) - [left, top]
        mask = Image.new("L", (right - left, bottom - top))
        draw = ImageDraw.Draw(mask)
        # Kept inside: a patch smaller than a pixel, or one on its edge, must leave its mark.
        inside = np.clip(corners - 0.5, 0, [right - left - 1, bottom - top - 1])
        for triangle in inside.tolist():
            draw.polygon([(u, v) for u, v in triangle], 255, 255)
        seen = np.asarray(mask, float)[..., None] / 255
        source = model.pages[item.page][top:bottom, left:right].astype(float)
        small = _shrunk(np.concatenate([source * seen, seen], 2), (w, h))
        canvas.lay(small[..., :3], small[..., 3], x, y)
        spot = corners / [right - left, bottom - top] * [w, h] + [x, y]
        coordinates.append(spot / [packed.width, packed.height])
    return canvas.picture(), coordinates


def write_glb(
    points: F64,
    faces: Ints,
    uv: F64 | None = None,
    image: bytes = b"",
    tint: F64 | None = None,
) -> bytes:
    """A plain unlit GLB, for gltfpack to simplify or compress."""
    near = points.astype("<f4")
    chunks = [near.tobytes(), faces.astype("<u4").tobytes()]
    attributes = {"POSITION": 0}
    primitive: dict[str, Any] = {"attributes": attributes, "indices": 1}
    accessors: list[dict[str, Any]] = [
        {
            "bufferView": 0,
            "componentType": 5126,
            "count": len(points),
            "type": "VEC3",
            "min": near.min(0).tolist(),
            "max": near.max(0).tolist(),
        },
        {"bufferView": 1, "componentType": 5125, "count": faces.size, "type": "SCALAR"},
    ]
    found: dict[str, Any] = {
        "asset": {"version": "2.0", "generator": SCHEMA},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [primitive]}],
        "accessors": accessors,
    }
    if uv is not None:
        chunks += [uv.astype("<f4").tobytes(), image]
        attributes["TEXCOORD_0"] = 2
        primitive["material"] = 0
        accessors.append({"bufferView": 2, "componentType": 5126, "count": len(uv), "type": "VEC2"})
        found |= {
            "extensionsUsed": ["KHR_materials_unlit"],
            "materials": [
                {
                    "pbrMetallicRoughness": {"baseColorTexture": {"index": 0}, "metallicFactor": 0},
                    "extensions": {"KHR_materials_unlit": {}},
                    "doubleSided": True,
                }
            ],
            "textures": [{"source": 0, "sampler": 0}],
            "samplers": [{"magFilter": 9729, "minFilter": 9987, "wrapS": 33071, "wrapT": 33071}],
            "images": [
                {
                    "bufferView": 3,
                    "mimeType": "image/png" if image[:4] == b"\x89PNG" else "image/jpeg",
                }
            ],
        }
    if tint is not None:
        rows = np.column_stack([tint, np.ones(len(tint))])
        attributes["COLOR_0"] = len(accessors)
        accessors.append(
            {
                "bufferView": len(chunks),
                "componentType": 5123,
                "normalized": True,
                "count": len(rows),
                "type": "VEC4",
            }
        )
        chunks.append(np.rint(np.clip(rows, 0, 1) * 65535).astype("<u2").tobytes())
    views, size = [], 0
    for index, chunk in enumerate(chunks):
        chunks[index] = chunk + b"\0" * (-len(chunk) % 4)
        views.append({"buffer": 0, "byteOffset": size, "byteLength": len(chunk)})
        size += len(chunks[index])
    found |= {"bufferViews": views, "buffers": [{"byteLength": size}]}
    text = json.dumps(found, separators=(",", ":")).encode()
    text += b" " * (-len(text) % 4)
    return b"".join(
        [
            struct.pack("<4sII", b"glTF", 2, 28 + len(text) + size),
            struct.pack("<I4s", len(text), b"JSON"),
            text,
            struct.pack("<I4s", size, b"BIN\0"),
            *chunks,
        ]
    )


def document(data: bytes) -> dict[str, Any]:
    length = struct.unpack_from("<I", data, 12)[0]
    found: dict[str, Any] = json.loads(data[20 : 20 + length])
    return found


def counts(data: bytes) -> tuple[int, int]:
    """Triangles, and the bytes the geometry takes once unpacked."""
    found = document(data)
    triangles = size = 0
    width = {5120: 1, 5121: 1, 5122: 2, 5123: 2, 5125: 4, 5126: 4}
    for mesh in found.get("meshes", []):
        for primitive in mesh["primitives"]:
            index = found["accessors"][primitive["indices"]]
            triangles += index["count"] // 3
            size += index["count"] * width[index["componentType"]]
            for name, which in primitive["attributes"].items():
                held = found["accessors"][which]
                if name == "COLOR_0":
                    size += held["count"] * 16  # The phone app holds it as four floats.
                    continue
                view = found["bufferViews"][held["bufferView"]]
                items = {"VEC2": 2, "VEC3": 3, "VEC4": 4}[held["type"]]
                each = -(-width[held["componentType"]] * items // 4) * 4
                size += held["count"] * max(each, int(view.get("byteStride", 0)))
    return triangles, size


@dataclasses.dataclass
class Settings:
    texture: int = TEXTURE
    triangles: int = TRIANGLES
    #: "ktx2" (stays compressed in graphics memory) or "jpeg".
    pictures: str = "ktx2"
    gltfpack: str = "gltfpack"
    #: gltfpack's picture quality, 1 to 10, and the larger, better kind.
    quality: int = 8
    uastc: bool = False
    workers: int = dataclasses.field(default_factory=lambda: os.cpu_count() or 1)


def _compress(settings: Settings) -> list[str]:
    # No gltfpack rounding: it is relative to each file, so shared points would drift apart.
    # Linear colors on points need 16 bits: 8 show as steps in dark places.
    flags = ["-c", "-noq", "-vc", "16"]
    if settings.pictures == "ktx2":
        flags += ["-tu" if settings.uastc else "-tc", "-tq", str(settings.quality)]
    return flags


def _gltfpack(raw: bytes, settings: Settings, flags: list[str]) -> bytes:
    with tempfile.TemporaryDirectory() as folder:
        source, target = Path(folder, "in.glb"), Path(folder, "out.glb")
        source.write_bytes(raw)
        command = [settings.gltfpack, "-i", str(source), "-o", str(target), *flags]
        done = subprocess.run(command, capture_output=True, text=True, check=False)  # noqa: S603
        if done.returncode or not target.is_file():
            raise RuntimeError(f"gltfpack failed: {(done.stderr or done.stdout).strip()[-400:]}")
        return target.read_bytes()


def simplify(points: F64, faces: Ints, error: float, lock: bool, settings: Settings) -> Surface:
    """Fewer triangles, nowhere further than about `error` metres from the surface.

    Paint is left out on purpose. A scan is painted in tens of thousands of small patches, and
    a simplifier that keeps their seams keeps most of the triangles.
    """
    spots, index = np.unique(points[faces.reshape(-1)], axis=0, return_inverse=True)
    whole = index.reshape(-1, 3)
    whole = whole[(whole != np.roll(whole, 1, axis=1)).all(1)]
    # gltfpack's error is a share of the model's longest side.
    share = error / max(float(np.ptp(spots, axis=0).max()), 1e-9)
    flags = ["-noq", "-si", "0.001", "-se", f"{min(share, 1):.8f}", *(["-slb"] if lock else [])]
    glb = paint_gaps._Glb(_gltfpack(write_glb(spots, whole), settings, flags))
    out, found, start = [], [], 0
    for mesh in glb.document.get("meshes", []):
        for primitive in mesh["primitives"]:
            rows = glb.rows(primitive["attributes"]["POSITION"]).astype(np.float64)
            out.append(rows)
            found.append(glb.rows(primitive["indices"]).astype(np.int64).reshape(-1, 3) + start)
            start += len(rows)
    if not found or not sum(len(f) for f in found):
        return spots, whole
    spots, index = np.unique(np.concatenate(out), axis=0, return_inverse=True)
    return spots, index.ravel()[np.concatenate(found)]


def _split(centres: F64, weight: F64) -> list[npt.NDArray[np.bool_]]:
    """Two halves of about the same weight, across the longest side."""
    axis = int(np.argmax(np.ptp(centres, axis=0)))
    order = np.argsort(centres[:, axis], kind="stable")
    total = np.cumsum(weight[order])
    cut = int(np.searchsorted(total, total[-1] / 2)) + 1
    cut = min(max(cut, 1), len(order) - 1)
    first = np.zeros(len(order), bool)
    first[order[:cut]] = True
    return [first, ~first]


def _quarters(model: Model, faces: Ints) -> list[Ints]:
    centres = model.points[model.faces[faces]].mean(1)
    # Paint and triangles both count, so neither ends up in one child.
    paint = _area(_pixels(model, faces))
    weight = paint / max(float(paint.sum()), 1e-12) + 1 / len(faces)
    out = []
    for half in _split(centres, weight):
        if half.sum() < 2:
            out.append(faces[half])
            continue
        out += [faces[half][q] for q in _split(centres[half], weight[half])]
    return [part for part in out if len(part)]


def _box(points: F64) -> list[float]:
    """A 3D Tiles box, Z up, from points that are Y up."""
    turned = np.stack([points[:, 0], -points[:, 2], points[:, 1]], 1)
    low, high = turned.min(0), turned.max(0)
    half = np.maximum((high - low) / 2, 1e-4)
    return [*((low + high) / 2).tolist(), half[0], 0, 0, 0, half[1], 0, 0, 0, half[2]]


def _normals(points: F64, faces: Ints) -> F64:
    a, b, c = (points[faces[:, i]] for i in range(3))
    normal = np.cross(b - a, c - a)
    return np.asarray(normal / np.maximum(np.linalg.norm(normal, axis=1), 1e-20)[:, None])


#: Across, down and out of the page for each of the six directions a patch can face.
_FACING = np.array(
    [
        [sign * np.roll([1, 0, 0], axis + 1), np.roll([1, 0, 0], axis + 2), sign * np.eye(3)[axis]]
        for axis in range(3)
        for sign in (1, -1)
    ],
    float,
)
#: A triangle may be painted from a direction it faces at least this much.
LEAST_FACING = 0.35


def charts(points: F64, faces: Ints) -> tuple[Ints, Ints]:
    """New patches for a simplified surface: per triangle its direction and its patch."""
    toward = _normals(points, faces) @ _FACING[:, 2].T
    way = np.argmax(toward, axis=1)
    edges = np.sort(faces[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2), axis=1)
    owner = np.repeat(np.arange(len(faces)), 3)
    order = np.lexsort(edges.T)
    same = (edges[order][1:] == edges[order][:-1]).all(1)
    left, right = owner[order][:-1][same], owner[order][1:][same]
    # Lone triangles turned a little otherwise join their neighbours: fewer, larger patches.
    for _ in range(8):
        votes = np.zeros((len(faces), 6))
        np.add.at(votes, (left, way[right]), 1)
        np.add.at(votes, (right, way[left]), 1)
        votes[np.arange(len(faces)), way] += 0.5
        votes[toward < LEAST_FACING] = -1
        votes[np.arange(len(faces)), np.argmax(toward, axis=1)] += 1e-3
        new = np.argmax(votes, axis=1)
        if (new == way).all():
            break
        way = new
    join = way[left] == way[right]
    label = np.arange(len(faces))
    a, b = left[join], right[join]
    while True:
        least = np.minimum(label[a], label[b])
        new = label.copy()
        np.minimum.at(new, a, least)
        np.minimum.at(new, b, least)
        new = new[new]
        if (new == label).all():
            break
        label = new
    return way, np.asarray(np.unique(label, return_inverse=True)[1].ravel())


def _srgb(linear: F64) -> F64:
    bent = 1.055 * np.maximum(linear, 0) ** (1 / 2.4) - 0.055
    return np.asarray(np.where(linear <= 0.0031308, linear * 12.92, bent) * 255)


def _paint_points(model: Model, faces: Ints, pixel: float) -> tuple[F64, F64]:
    """Colors of the full surface at points about half a `pixel` apart, and those points moved
    one `pixel` out of the surface, so that the two sides of a thin thing stay apart."""
    corners = model.points[model.faces[faces]]
    area = _area(corners)
    # About nine looks per pixel: each point is the average of the two or so around it.
    want = area * (3 / pixel) ** 2
    many = np.floor(np.cumsum(want) + 0.5).astype(np.int64)
    many = np.diff(many, prepend=0)
    many[int(np.argmax(area))] = max(1, many[int(np.argmax(area))])
    which = np.repeat(np.arange(len(faces)), many)
    turn = np.arange(len(which))[:, None] * [0.7548776662466927, 0.5698402909980532] % 1
    flip = turn.sum(1) > 1
    turn[flip] = 1 - turn[flip]
    share = np.column_stack([1 - turn.sum(1), turn])
    place = np.einsum("ij,ijk->ik", share, corners[which])
    normal = _normals(model.points, model.faces[faces])[which]
    place += normal * pixel
    spot = np.einsum("ij,ijk->ik", share, _pixels(model, faces)[which]).astype(np.int64)
    color = np.zeros((len(which), 3))
    home = model.page[faces][which]
    for number in np.unique(home):
        page, mine = model.pages[number], home == number
        x = np.clip(spot[mine, 0], 0, page.shape[1] - 1)
        y = np.clip(spot[mine, 1], 0, page.shape[0] - 1)
        color[mine] = page[y, x]
    shade = np.einsum("ij,ijk->ik", share, model.tint[model.faces[faces]][which])
    dyed = (shade < 1).any(1)
    color[dyed] = _srgb(paint_gaps._linear(color[dyed]) * shade[dyed])
    cell = np.floor((place - place.min(0)) / (pixel / 2)).astype(np.int64)
    span = cell.max(0) + 1
    key = (cell[:, 0] * span[1] + cell[:, 1]) * span[2] + cell[:, 2]
    _, index, count = np.unique(key, return_inverse=True, return_counts=True)
    rows = np.column_stack([place, color])
    mean = np.column_stack([np.bincount(index.ravel(), rows[:, i]) for i in range(6)])
    mean /= count[:, None]
    return mean[:, :3], mean[:, 3:]


def repaint(
    model: Model, faces: Ints, surface: Surface, limit: int
) -> tuple[U8, F64, F64, Ints, float]:
    """A new picture for a simplified part of the model. Returns the picture, the points,
    their texture coordinates, the triangles and the size of a pixel in metres."""
    # Only this needs scipy, and only a model that is cut into blocks needs this.
    from scipy.spatial import KDTree

    points, whole = surface
    way, label = charts(points, whole)
    count = int(label.max()) + 1
    flat = np.einsum("ijk,ilk->ijl", points[whole], _FACING[way])
    low = np.full((count, 2), np.inf)
    high = np.full((count, 2), -np.inf)
    np.minimum.at(low, label, flat[..., :2].min(1))
    np.maximum.at(high, label, flat[..., :2].max(1))
    finest = _grain(model, faces)
    packed = pack(np.maximum(high - low, 1e-9) / finest, limit)
    if packed is None:
        raise ValueError(f"{count} patches do not fit in {limit} px")
    pixel = finest / packed.scale
    at = np.array(packed.at)
    spot = (flat[..., :2] - low[label, None]) / pixel + at[label, None]

    seen = Image.new("I", (packed.width, packed.height))
    draw = ImageDraw.Draw(seen)
    edge = _sizes((high - low) / finest, packed.scale)
    inside = np.clip(spot - 0.5, at[label, None], (at + edge - 1)[label, None])
    for index, triangle in enumerate(inside.tolist()):
        draw.polygon([(u, v) for u, v in triangle], index + 1, index + 1)
    rows, columns = np.nonzero(np.asarray(seen))
    hit = np.asarray(seen)[rows, columns].astype(np.int64) - 1
    across = np.column_stack([columns, rows]) + 0.5 - at[label[hit]]
    across = across * pixel + low[label[hit]]
    normal = _normals(points, whole)
    turned = np.einsum("ij,ikj->ik", normal, _FACING[way])
    first = flat[hit, 0]
    slope = -turned[hit, :2] / np.maximum(turned[hit, 2:], 0.05)
    depth = first[:, 2] + (slope * (across - first[:, :2])).sum(1)
    # Pixels just outside a steep triangle must not run away along its plane.
    depth = np.clip(depth, flat[hit, :, 2].min(1) - pixel, flat[hit, :, 2].max(1) + pixel)
    place = np.einsum("ij,ijk->ik", np.column_stack([across, depth]), _FACING[way[hit]])
    paint, color = _paint_points(model, faces, pixel)
    near = min(4, len(paint))
    far, which = KDTree(paint).query(place + normal[hit] * pixel, k=near)
    far, which = far.reshape(-1, near), which.reshape(-1, near)
    share = 1 / (far + pixel / 8) ** 2
    mixed = (color[which] * share[..., None]).sum(1) / share.sum(1)[:, None]

    full = np.zeros((packed.height, packed.width, 3))
    full[rows, columns] = mixed
    mask = np.zeros((packed.height, packed.width))
    mask[rows, columns] = 1
    canvas = _Canvas(packed)
    for (w, h), (x, y) in zip(edge.tolist(), packed.at, strict=True):
        canvas.lay(full[y : y + h, x : x + w], mask[y : y + h, x : x + w], x, y)
    # A point gets one vertex per patch it is in.
    key = whole.reshape(-1) + len(points) * np.repeat(label, 3)
    _, one, index = np.unique(key, return_index=True, return_inverse=True)
    uv = spot.reshape(-1, 2)[one] / [packed.width, packed.height]
    return canvas.picture(), points[whole.reshape(-1)[one]], uv, index.reshape(-1, 3), pixel


@dataclasses.dataclass
class _Plan:
    """A block whose file is being written."""

    content: Future[tuple[F64, float, dict[str, Any]]]
    children: list[_Plan]


def _content(
    model: Model, faces: Ints, settings: Settings, path: Path, leaf: Packed | None
) -> tuple[F64, float, dict[str, Any]]:
    """Write one block. Returns its points, its error in metres and its content entry."""
    if leaf is not None:
        items = patches(model, faces)
        image, coordinates = picture(model, items, leaf)
        pixel = _grain(model, faces) / leaf.scale
        error = 0.0
        corners = model.faces[np.concatenate([item.faces for item in items])].reshape(-1)
        # A vertex belongs to one patch: triangles that share one are in the same patch.
        used, first, index = np.unique(corners, return_index=True, return_inverse=True)
        points, uv = model.points[used], np.concatenate(coordinates).reshape(-1, 2)[first]
        whole = index.reshape(-1, 3)
        tint = model.tint[used] if (model.tint[used] < 1).any() else None
    else:
        tint = None
        surface = float(_area(model.points[model.faces[faces]]).sum())
        # The size of a pixel once packed, near enough: the patches need the simple surface.
        error = math.sqrt(surface / (settings.texture**2 * 0.6))
        simple = simplify(model.points, model.faces[faces], error, path.stem != ROOT, settings)
        image, points, uv, whole, pixel = repaint(model, faces, simple, settings.texture)
    store = io.BytesIO()
    if settings.pictures == "ktx2":
        Image.fromarray(image).save(store, "PNG", compress_level=1)
    else:
        Image.fromarray(image).save(store, "JPEG", quality=JPEG_QUALITY, subsampling=0)
    raw = write_glb(points, whole, np.rint(uv * 65536) / 65536, store.getvalue(), tint)
    data = _gltfpack(raw, settings, _compress(settings))
    path.write_bytes(data)
    triangles, geometry = counts(data)
    height, width = image.shape[:2]
    pixels = width * height * 4 / 3
    extras = {
        "bytes": len(data),
        "gpuBytes": round(geometry + pixels * (1 if settings.pictures == "ktx2" else 4)),
        "triangles": triangles,
        "textures": [[width, height, settings.pictures]],
        "pxPerCm": round(0.01 / pixel, 2) if pixel else 0,
        "shapeErrorMm": round(error * 1000, 2),
    }
    worst = 0.0 if leaf is not None else max(error, pixel)
    return points, worst, {"uri": path.name, "extras": extras}


def _leaf(model: Model, faces: Ints, settings: Settings) -> Packed | None:
    """How a part keeps every pixel and triangle in one block, or None if it is too much."""
    if len(faces) > settings.triangles:
        return None
    spans = _spans(patches(model, faces))
    packed = pack(spans, settings.texture)
    if packed is not None and packed.scale >= 1:
        return packed
    return None


def _plan(
    model: Model,
    faces: Ints,
    settings: Settings,
    path: Path,
    pool: ThreadPoolExecutor,
    depth: int = 0,
) -> _Plan:
    leaf = _leaf(model, faces, settings)
    if leaf is None and depth >= DEPTH:
        raise ValueError("the model does not divide into blocks")
    content = pool.submit(_content, model, faces, settings, path, leaf)
    parts = _quarters(model, faces) if leaf is None else []
    return _Plan(
        content,
        [
            _plan(model, part, settings, path.with_stem(f"{path.stem}-{i}"), pool, depth + 1)
            for i, part in enumerate(parts)
        ],
    )


def _tile(plan: _Plan) -> dict[str, Any]:
    points, error, content = plan.content.result()
    children = [_tile(child) for child in plan.children]
    tile: dict[str, Any] = {
        "boundingVolume": {"box": _box(points)},
        "geometricError": max([error, *(c["geometricError"] for c in children)]),
        "refine": "REPLACE",
        "content": content,
    }
    return {**tile, "children": children} if children else tile


def walk(tile: dict[str, Any]) -> list[dict[str, Any]]:
    return [tile, *(t for child in tile.get("children", []) for t in walk(child))]


def cut(data: bytes, folder: Path, settings: Settings | None = None) -> dict[str, Any]:
    """Write the blocks of the GLB `data` into `folder`. Returns the tileset."""
    settings = settings or Settings()
    if settings.pictures not in ("ktx2", "jpeg"):
        raise ValueError(f"no such picture kind: {settings.pictures}")
    if settings.texture < 64 or settings.texture % 4:
        raise ValueError("a block's picture needs a side of at least 64, a multiple of 4")
    folder.mkdir(parents=True, exist_ok=True)
    if any(folder.iterdir()):
        raise ValueError(f"{folder} is not empty")
    source = read(data)
    model = without_slivers(split_large(source, settings.texture / 2))
    # The pictures are numpy and gltfpack is its own process, so threads are enough.
    with ThreadPoolExecutor(settings.workers) as pool:
        try:
            root = _tile(
                _plan(model, np.arange(len(model.faces)), settings, folder / f"{ROOT}.glb", pool)
            )
        except BaseException:
            pool.shutdown(cancel_futures=True)
            raise
    tileset = {
        "asset": {
            "version": "1.1",
            "extras": {
                "schema": SCHEMA,
                "glbUp": "Y",
                "pictures": settings.pictures,
                "sourceTriangles": len(source.faces),
                "targetPxPerCm": round(0.01 / _grain(model, np.arange(len(model.faces))), 2),
            },
        },
        "geometricError": root["geometricError"] * 2,
        "root": root,
    }
    (folder / "tileset.json").write_text(json.dumps(tileset, separators=(",", ":")))
    return tileset


def summary(tileset: dict[str, Any]) -> str:
    blocks = [(len(t["content"]["uri"].split("-")) - 1, t) for t in walk(tileset["root"])]
    lines = ["level  blocks  px/cm  triangles      MB  GPU MB"]
    for level in range(max(at for at, _ in blocks) + 1):
        extras = [t["content"]["extras"] for at, t in blocks if at == level]
        lines.append(
            f"{level:5}  {len(extras):6}  {np.median([e['pxPerCm'] for e in extras]):5.1f}"
            f"  {sum(e['triangles'] for e in extras):9}"
            f"  {sum(e['bytes'] for e in extras) / 1e6:6.1f}"
            f"  {sum(e['gpuBytes'] for e in extras) / 1e6:6.1f}"
        )
    return "\n".join(lines)


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Cut a finished model into detail blocks.")
    parser.add_argument("model", type=Path)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--texture", type=int, default=TEXTURE)
    parser.add_argument("--triangles", type=int, default=TRIANGLES)
    parser.add_argument("--pictures", choices=("ktx2", "jpeg"), default="ktx2")
    parser.add_argument("--quality", type=int, default=8)
    parser.add_argument("--uastc", action="store_true")
    parser.add_argument("--gltfpack", default="gltfpack")
    given = vars(parser.parse_args(arguments))
    model, folder = given.pop("model"), given.pop("folder")
    sys.stdout.write(summary(cut(model.read_bytes(), folder, Settings(**given))) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
