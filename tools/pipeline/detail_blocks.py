"""Cut a finished textured model into detail blocks a viewer can load bit by bit.

One GLB in, a 3D Tiles 1.1 tree out (`tileset.json` plus one GLB per block). The root is the
whole place, coarse. Each block below it covers a part, sharper, down to leaves that keep
every color pixel and triangle of the source. A viewer replaces a block by its children once
they are all ready.

- A block holds whole triangles and one picture. How sharp the picture is follows from what
  fits in `texture` pixels a side; a block that cannot hold its part at full sharpness, or
  has too many triangles, gets children.
- Coarser blocks are simplified up to a shape error as large as one of their color pixels.
  The outline of every block is locked at every level, so neighbours of different levels
  share the same edges and no crack shows.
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
#: A tree deeper than this has stopped getting anywhere.
DEPTH = 16

F64 = npt.NDArray[np.float64]
Ints = npt.NDArray[np.int64]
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
    return Model(
        np.rint(points / GRID) * GRID,
        np.concatenate([p.uv for p in parts]),
        np.concatenate([p.faces + start for p, start in zip(parts, starts, strict=False)]),
        np.concatenate([np.full(len(p.faces), used.index(p.image)) for p in parts]),
        [paint_gaps._page(glb, i) for i in used],
    )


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


Packing = tuple[list[Patch], Packed]


def _sizes(items: list[Patch], scale: float) -> Ints:
    spans = np.array([[p.box[2] - p.box[0], p.box[3] - p.box[1]] for p in items])
    return np.asarray(np.maximum(np.ceil(spans * scale - 1e-9), 1).astype(np.int64))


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


def pack(items: list[Patch], limit: int) -> Packed:
    """The sharpest picture of at most `limit` px a side that holds every patch."""
    for gutter in GUTTERS:
        packed = _packed(items, limit, gutter)
        if packed is None:
            continue
        sizes = _sizes(items, packed.scale)
        lost = 1 - float(sizes.prod(1).sum()) / float(_room(sizes, gutter).prod(1).sum())
        # At full sharpness the gutter costs memory, not sharpness.
        if lost <= GUTTER_SHARE or packed.scale >= 1 or gutter == GUTTERS[-1]:
            return packed
    raise ValueError(f"{len(items)} patches do not fit in {limit} px")


def _packed(items: list[Patch], limit: int, gutter: int) -> Packed | None:
    room = _room(_sizes(items, 1.0), gutter)
    scale = min(1.0, limit * math.sqrt(FILL / float(room.prod(1).sum())))
    while scale > 1e-3:
        room = _room(_sizes(items, scale), gutter)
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


def picture(model: Model, items: list[Patch], packed: Packed) -> tuple[U8, list[F64]]:
    """The block's picture, and per patch the texture coordinates of its triangles."""
    color = np.zeros((packed.height, packed.width, 3))
    weight = np.zeros((packed.height, packed.width))
    sizes = _sizes(items, packed.scale)
    coordinates = []
    for item, (w, h), (x, y) in zip(items, sizes.tolist(), packed.at, strict=True):
        left, top, right, bottom = item.box
        corners = _pixels(model, item.faces) - [left, top]
        mask = Image.new("L", (right - left, bottom - top))
        draw = ImageDraw.Draw(mask)
        for triangle in corners:
            draw.polygon([(float(u) - 0.5, float(v) - 0.5) for u, v in triangle], 255, 255)
        seen = np.asarray(mask, float)[..., None] / 255
        source = model.pages[item.page][top:bottom, left:right].astype(float)
        small = _shrunk(np.concatenate([source * seen, seen], 2), (w, h))
        # Filled from this patch alone, then its edge repeated to the end of its last cell.
        own = _filled(small[..., :3], np.where(small[..., 3] > 1e-6, small[..., 3], 0))
        g = packed.gutter
        wide, tall = _room(np.array([w, h]), g).tolist()
        own = np.pad(own, ((g, tall - h - g), (g, wide - w - g), (0, 0)), "edge")
        color[y - g : y - g + tall, x - g : x - g + wide] = own
        weight[y - g : y - g + tall, x - g : x - g + wide] = 1
        spot = corners / [right - left, bottom - top] * [w, h] + [x, y]
        coordinates.append(spot / [packed.width, packed.height])
    full = _filled(color, weight)
    return np.clip(np.rint(full), 0, 255).astype(np.uint8), coordinates


def write_glb(points: F64, uv: F64, faces: Ints, image: bytes, kind: str) -> bytes:
    """A plain unlit GLB, for gltfpack to simplify and compress."""
    near = points.astype("<f4")
    chunks = [near.tobytes(), uv.astype("<f4").tobytes(), faces.astype("<u4").tobytes(), image]
    views, size = [], 0
    for index, chunk in enumerate(chunks):
        chunks[index] = chunk + b"\0" * (-len(chunk) % 4)
        views.append({"buffer": 0, "byteOffset": size, "byteLength": len(chunk)})
        size += len(chunks[index])
    document = {
        "asset": {"version": "2.0", "generator": SCHEMA},
        "extensionsUsed": ["KHR_materials_unlit"],
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [
            {
                "primitives": [
                    {"attributes": {"POSITION": 0, "TEXCOORD_0": 1}, "indices": 2, "material": 0}
                ]
            }
        ],
        "materials": [
            {
                "pbrMetallicRoughness": {"baseColorTexture": {"index": 0}, "metallicFactor": 0},
                "extensions": {"KHR_materials_unlit": {}},
                "doubleSided": True,
            }
        ],
        "textures": [{"source": 0, "sampler": 0}],
        "samplers": [{"magFilter": 9729, "minFilter": 9987, "wrapS": 33071, "wrapT": 33071}],
        "images": [{"bufferView": 3, "mimeType": kind}],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": len(points),
                "type": "VEC3",
                "min": near.min(0).tolist(),
                "max": near.max(0).tolist(),
            },
            {"bufferView": 1, "componentType": 5126, "count": len(uv), "type": "VEC2"},
            {"bufferView": 2, "componentType": 5125, "count": faces.size, "type": "SCALAR"},
        ],
        "bufferViews": views,
        "buffers": [{"byteLength": size}],
    }
    text = json.dumps(document, separators=(",", ":")).encode()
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
            for which in primitive["attributes"].values():
                held = found["accessors"][which]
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


def _command(source: Path, target: Path, settings: Settings, error: float | None) -> list[str]:
    command = [settings.gltfpack, "-i", str(source), "-o", str(target)]
    # Not gltfpack's rounding: it is relative to each file, so shared points would drift apart.
    command += ["-c", "-noq"]
    if settings.pictures == "ktx2":
        command += ["-tu" if settings.uastc else "-tc", "-tq", str(settings.quality)]
    if error is not None:
        # The error decides, not a count: simplify as far as it allows.
        command += ["-si", "0.001", "-se", f"{min(error, 1):.8f}", "-slb"]
    return command


def _gltfpack(raw: bytes, settings: Settings, error: float | None) -> bytes:
    with tempfile.TemporaryDirectory() as folder:
        source, target = Path(folder, "in.glb"), Path(folder, "out.glb")
        source.write_bytes(raw)
        command = _command(source, target, settings, error)
        done = subprocess.run(command, capture_output=True, text=True, check=False)  # noqa: S603
        if done.returncode or not target.is_file():
            raise RuntimeError(f"gltfpack failed: {(done.stderr or done.stdout).strip()[-400:]}")
        return target.read_bytes()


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


@dataclasses.dataclass
class _Plan:
    """A block whose file is being written."""

    faces: Ints
    content: Future[tuple[F64, float, dict[str, Any]]]
    children: list[_Plan]


def _content(
    model: Model, faces: Ints, settings: Settings, path: Path, leaf: bool, packing: Packing
) -> tuple[F64, float, dict[str, Any]]:
    """Write one block. Returns its points, its error in metres and its content entry."""
    items, packed = packing
    image, coordinates = picture(model, items, packed)
    surface = float(_area(model.points[model.faces[faces]]).sum())
    paint = float(_area(_pixels(model, faces)).sum()) * packed.scale**2
    pixel = math.sqrt(surface / paint) if paint > 0 else 0.0

    corners = model.faces[np.concatenate([item.faces for item in items])].reshape(-1)
    spots = np.concatenate(coordinates).reshape(-1, 2)
    # A vertex belongs to one patch: triangles that share one are in the same patch.
    used, first, index = np.unique(corners, return_index=True, return_inverse=True)
    points = model.points[used]
    store = io.BytesIO()
    if settings.pictures == "ktx2":
        Image.fromarray(image).save(store, "PNG", compress_level=1)
    else:
        Image.fromarray(image).save(store, "JPEG", quality=JPEG_QUALITY, subsampling=0)
    kind = "image/png" if settings.pictures == "ktx2" else "image/jpeg"
    raw = write_glb(
        points, np.rint(spots[first] * 65536) / 65536, index.reshape(-1, 3), store.getvalue(), kind
    )
    # gltfpack's error is a share of the model's longest side.
    data = _gltfpack(raw, settings, None if leaf else pixel / float(np.ptp(points, axis=0).max()))
    path.write_bytes(data)
    triangles, geometry = counts(data)
    pixels = packed.width * packed.height * 4 / 3
    extras = {
        "bytes": len(data),
        "gpuBytes": round(geometry + pixels * (1 if settings.pictures == "ktx2" else 4)),
        "triangles": triangles,
        "textures": [[packed.width, packed.height, settings.pictures]],
        "pxPerCm": round(0.01 / pixel, 2) if pixel else 0,
        "shapeErrorMm": 0 if leaf else round(pixel * 1000, 2),
    }
    return points, 0.0 if leaf else pixel, {"uri": path.name, "extras": extras}


def _plan(
    model: Model,
    faces: Ints,
    settings: Settings,
    path: Path,
    pool: ThreadPoolExecutor,
    depth: int = 0,
) -> _Plan:
    items = patches(model, faces)
    packed = pack(items, settings.texture)
    leaf = (packed.scale >= 1 and len(faces) <= settings.triangles) or len(faces) < 8
    if not leaf and depth >= DEPTH:
        raise ValueError("the model does not divide into blocks")
    content = pool.submit(_content, model, faces, settings, path, leaf, (items, packed))
    parts = [] if leaf else _quarters(model, faces)
    return _Plan(
        faces,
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
    model = read(data)
    # The pictures are numpy and gltfpack is its own process, so threads are enough.
    with ThreadPoolExecutor(settings.workers) as pool:
        try:
            root = _tile(
                _plan(model, np.arange(len(model.faces)), settings, folder / "b.glb", pool)
            )
        except BaseException:
            pool.shutdown(cancel_futures=True)
            raise
    surface = float(_area(model.points[model.faces]).sum())
    paint = float(_area(_pixels(model, np.arange(len(model.faces)))).sum())
    tileset = {
        "asset": {
            "version": "1.1",
            "extras": {
                "schema": SCHEMA,
                "glbUp": "Y",
                "pictures": settings.pictures,
                "sourceTriangles": len(model.faces),
                "targetPxPerCm": round(0.01 * math.sqrt(paint / surface), 2),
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
