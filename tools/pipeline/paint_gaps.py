"""Colour the surfaces of a finished GLB that no photo saw.

TextureMesh points every such triangle at one spot of its atlas and paints that spot, and
all the unused space between the photo pieces, in `--empty-color` (orange by default). On
the web that was bright orange patches, and orange specks where a shrunk texture blends a
piece's edge with the space beside it.

Here an unseen triangle gets a vertex colour spread over the surface from the photo
textured triangles around it, and samples a white spot of the atlas. The unused space takes
the colour of the nearest photo piece. A loose fragment no photo saw at all has nothing to
take a colour from and is dropped.

It works on the packed GLB, so the same code repairs models published before it existed
(apps/api/app/services/mesh_repaint.py). Painting twice changes nothing.
"""

from __future__ import annotations

import io
import json
import struct
from dataclasses import dataclass
from typing import Any

import numpy as np
import numpy.typing as npt
from PIL import Image, ImageDraw, ImageFilter

F64 = npt.NDArray[np.float64]
Ints = npt.NDArray[np.int64]
Bool = npt.NDArray[np.bool_]

JPEG_QUALITY = 88
#: Side of the white spot: one JPEG block of a colour-subsampled image, so its neighbours
#: cannot tint it.
SPOT = 16
#: Pixels kept around every photo piece, for the blend at its edge. TextureMesh cuts them
#: with 2 to spare, but the second one already carries some of the fill colour (JPEG).
MARGIN = 1
#: Rounds of averaging that smooth the spread colours.
SMOOTH = 60
#: Rows of a page filled at once.
STRIP = 256
MARK = "gapsPainted"

_TYPES = {5120: "<i1", 5121: "<u1", 5122: "<i2", 5123: "<u2", 5125: "<u4", 5126: "<f4"}
_WIDTH = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}


@dataclass
class _Part:
    """One textured primitive."""

    primitive: dict[str, Any]
    faces: Ints
    points: F64
    #: Texture coordinates in 0..1, and as stored.
    uv: F64
    raw: npt.NDArray[Any]
    #: The least texture coordinate that can be stored.
    low: F64
    image: int
    empty: Bool


class _Glb:
    def __init__(self, data: bytes) -> None:
        magic, _, _ = struct.unpack_from("<4sII", data)
        length, kind = struct.unpack_from("<I4s", data, 12)
        if magic != b"glTF" or kind != b"JSON":
            raise ValueError("not a GLB")
        self.document: dict[str, Any] = json.loads(data[20 : 20 + length])
        # Windows on `data`, not copies: a large model is 70 MB, most of it textures.
        blob = memoryview(data)[28 + length :]
        self.views: list[bytes | memoryview] = [
            blob[v.get("byteOffset", 0) : v.get("byteOffset", 0) + v["byteLength"]]
            for v in self.document.get("bufferViews", [])
        ]

    def rows(self, index: int) -> npt.NDArray[Any]:
        """An accessor's stored values, one row each."""
        a = self.document["accessors"][index]
        view = self.document["bufferViews"][a["bufferView"]]
        kind, width = np.dtype(_TYPES[a["componentType"]]), _WIDTH[a["type"]]
        stride = view.get("byteStride") or kind.itemsize * width
        return np.ndarray(
            (a["count"], width),
            kind,
            self.views[a["bufferView"]],
            a.get("byteOffset", 0),
            (stride, kind.itemsize),
        ).copy()

    def values(self, index: int) -> F64:
        """The same as the numbers they stand for."""
        raw = self.rows(index)
        out = raw.astype(np.float64)
        if self.document["accessors"][index].get("normalized"):
            out = np.maximum(out / np.iinfo(raw.dtype).max, -1.0)
        return out

    def add(self, data: bytes, **accessor: Any) -> int:
        """A new view, and an accessor over it."""
        view: dict[str, Any] = {"buffer": 0}
        if "target" in accessor:
            view["target"] = accessor.pop("target")
        self.document["bufferViews"].append(view)
        self.views.append(data)
        self.document["accessors"].append({"bufferView": len(self.views) - 1, **accessor})
        return len(self.document["accessors"]) - 1

    def write_rows(self, index: int, values: npt.NDArray[Any]) -> None:
        a = self.document["accessors"][index]
        view = self.document["bufferViews"][a["bufferView"]]
        packed = values.dtype.itemsize * values.shape[1]
        stride = view.get("byteStride") or packed
        data = bytearray(self.views[a["bufferView"]])
        out = np.ndarray(
            values.shape,
            values.dtype,
            data,
            a.get("byteOffset", 0),
            (stride, values.dtype.itemsize),
        )
        out[:] = values
        self.views[a["bufferView"]] = bytes(data)

    def _prune(self) -> None:
        """Forget the accessors a repaint replaced."""
        users = [
            primitive
            for mesh in self.document.get("meshes", [])
            for primitive in mesh["primitives"]
        ]
        if any({"targets", "extensions"} & p.keys() for p in users) or (
            {"skins", "animations"} & self.document.keys()
        ):
            return  # Something else may name an accessor. A scan mesh has none of these.
        used = {i for p in users for i in p["attributes"].values()}
        used |= {p["indices"] for p in users if "indices" in p}
        moved = {old: new for new, old in enumerate(sorted(used))}
        for p in users:
            p["attributes"] = {k: moved[i] for k, i in p["attributes"].items()}
            if "indices" in p:
                p["indices"] = moved[p["indices"]]
        self.document["accessors"] = [self.document["accessors"][i] for i in sorted(used)]

    def pack(self) -> bytes:
        self._prune()
        used = {a["bufferView"] for a in self.document["accessors"] if "bufferView" in a}
        used |= {i["bufferView"] for i in self.document.get("images", []) if "bufferView" in i}
        chunks, size = list[bytes | memoryview](), 0
        views, moved = list[dict[str, Any]](), dict[int, int]()
        for index, (view, data) in enumerate(
            zip(self.document["bufferViews"], self.views, strict=True)
        ):
            if index not in used:
                continue
            moved[index] = len(views)
            chunks.append(b"\0" * (-size % 8))
            size += len(chunks[-1])
            views.append({**view, "byteOffset": size, "byteLength": len(data)})
            chunks.append(data)
            size += len(data)
        chunks.append(b"\0" * (-size % 4))
        size += len(chunks[-1])
        for item in [*self.document["accessors"], *self.document.get("images", [])]:
            if "bufferView" in item:
                item["bufferView"] = moved[item["bufferView"]]
        self.document["bufferViews"] = views
        self.document["buffers"] = [{"byteLength": size}]
        text = json.dumps(self.document, separators=(",", ":")).encode()
        text += b" " * (-len(text) % 4)
        head = struct.pack("<4sII", b"glTF", 2, 28 + len(text) + size)
        return b"".join(
            [
                head,
                struct.pack("<I4s", len(text), b"JSON"),
                text,
                struct.pack("<I4s", size, b"BIN\0"),
                *chunks,
            ]
        )


def _place(document: dict[str, Any], node: dict[str, Any]) -> tuple[F64, F64]:
    """(3x3, shift) of a node. gltfpack writes one level of them."""
    if "matrix" in node:
        m = np.asarray(node["matrix"], np.float64).reshape(4, 4).T
        return m[:3, :3], m[:3, 3]
    if "rotation" in node:
        raise ValueError("a rotated node")
    scale = np.diag(np.asarray(node.get("scale", [1, 1, 1]), np.float64))
    return scale, np.asarray(node.get("translation", [0, 0, 0]), np.float64)


def _texture(document: dict[str, Any], primitive: dict[str, Any]) -> dict[str, Any] | None:
    if "material" not in primitive:
        return None
    pbr = document["materials"][primitive["material"]].get("pbrMetallicRoughness", {})
    found: dict[str, Any] | None = pbr.get("baseColorTexture")
    return found


def _parts(glb: _Glb) -> list[_Part]:
    document, out = glb.document, []
    for node in document.get("nodes", []):
        if "mesh" not in node:
            continue
        turn, shift = _place(document, node)
        for primitive in document["meshes"][node["mesh"]]["primitives"]:
            entry, attributes = _texture(document, primitive), primitive["attributes"]
            if entry is None or "TEXCOORD_0" not in attributes or primitive.get("mode", 4) != 4:
                continue
            move = entry.get("extensions", {}).get("KHR_texture_transform", {})
            raw = glb.rows(attributes["TEXCOORD_0"])
            uv = glb.values(attributes["TEXCOORD_0"]) * move.get("scale", [1, 1])
            points = glb.values(attributes["POSITION"]) @ turn.T + shift
            faces = (
                glb.rows(primitive["indices"]).astype(np.int64).reshape(-1, 3)
                if "indices" in primitive
                else np.arange(len(points)).reshape(-1, 3)
            )
            corners = raw[faces]
            point = (corners == corners[:, :1]).all((1, 2))
            empty = np.zeros(len(faces), bool)
            if point.any():
                # A tiny textured triangle can round to a point too. The unseen ones all
                # share one, which nothing else touches.
                spots, which, count = np.unique(
                    corners[point, 0], axis=0, return_inverse=True, return_counts=True
                )
                empty[np.flatnonzero(point)[which.ravel() == int(np.argmax(count))]] = True
                if count.max() < 2 and len(spots) > 1:
                    empty[:] = False
            out.append(
                _Part(
                    primitive,
                    faces,
                    points,
                    uv + move.get("offset", [0, 0]),
                    raw,
                    np.asarray(move.get("offset", [0, 0]), np.float64)
                    if raw.dtype.kind == "u"
                    else np.zeros(2),
                    document["textures"][entry["index"]]["source"],
                    empty,
                )
            )
    return out


def _page(glb: _Glb, index: int) -> npt.NDArray[np.uint8]:
    """One atlas page, unpacked: 48 MB at 4096 px, so callers hold one at a time."""
    view = glb.views[glb.document["images"][index]["bufferView"]]
    with Image.open(io.BytesIO(view)) as picture:
        return np.asarray(picture if picture.mode == "RGB" else picture.convert("RGB"))


def _covered(shape: tuple[int, int], parts: list[_Part]) -> Bool:
    """Atlas pixels some photo textured triangle uses."""
    height, width = shape
    mask = Image.new("L", (width, height))
    draw = ImageDraw.Draw(mask)
    for part in parts:
        faces = part.faces[~part.empty]
        for start in range(0, len(faces), 50_000):
            at = part.uv[faces[start : start + 50_000]] * [width, height] - 0.5
            for triangle in at.reshape(-1, 6).tolist():
                draw.polygon(triangle, fill=255, outline=255)
    return np.asarray(mask) > 0


def _around(covered: Bool) -> Bool:
    """`covered` and `MARGIN` pixels around it."""
    mask = Image.fromarray(covered.astype(np.uint8) * 255)
    return np.asarray(mask.filter(ImageFilter.MaxFilter(2 * MARGIN + 1))) > 0


def _spread_pixels(page: npt.NDArray[np.uint8], covered: Bool) -> npt.NDArray[np.uint8]:
    """`page` with everything not covered taken from covered pixels near it."""
    # Halve until one pixel is left, averaging covered pixels only; then fill each size's
    # holes from the size below. Whole numbers and in place: a 4K page is 48 MB.
    levels = [(page.copy(), covered)]
    while max(levels[-1][1].shape) > 1:
        colour, known = levels[-1]
        pad = [(0, n % 2) for n in known.shape]
        if any(b for _, b in pad):
            colour, known = np.pad(colour, [*pad, (0, 0)]), np.pad(known, pad)
        quads = [(slice(y, None, 2), slice(x, None, 2)) for y in (0, 1) for x in (0, 1)]
        count = sum(known[q].astype(np.uint16) for q in quads)
        summed = sum(colour[q].astype(np.uint16) * known[q][..., None] for q in quads)
        mean = summed // np.maximum(count, 1)[..., None]
        levels.append((mean.astype(np.uint8), np.asarray(count > 0)))
    filled = levels.pop()[0]
    while levels:
        colour, known = levels.pop()
        # A strip of rows at a time: the list of holes is eight times the size of the mask.
        for top in range(0, len(known), STRIP):
            y, x = np.nonzero(~known[top : top + STRIP])
            y += top
            colour[y, x] = filled[y // 2, x // 2]
        filled = colour
    return filled


def _spot(covered: Bool, low: F64) -> tuple[int, int] | None:
    """The corner (x, y) of an unused, block aligned square of the atlas, whose texture
    coordinates are at least `low`: the stored ones cannot say less than their offset."""
    h, w = (n // SPOT for n in covered.shape)
    if not h or not w:
        return None
    blocks = covered[: h * SPOT, : w * SPOT].reshape(h, SPOT, w, SPOT).any((1, 3))
    free = np.argwhere(~blocks)
    middle = (free[:, ::-1] * SPOT + SPOT / 2) / [covered.shape[1], covered.shape[0]]
    free = free[(middle >= low).all(1)]
    return (int(free[0][1]) * SPOT, int(free[0][0]) * SPOT) if len(free) else None


def _linear(srgb: F64) -> F64:
    c = srgb / 255
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def _photo_colours(glb: _Glb, parts: list[_Part]) -> list[F64]:
    """Per part: the linear colour at the middle of every triangle a photo saw."""
    out: dict[int, F64] = {}
    for image in {p.image for p in parts}:
        page = _page(glb, image)
        size = np.array([page.shape[1], page.shape[0]])
        for index, part in enumerate(parts):
            if part.image == image:
                at = part.uv[part.faces[~part.empty]].mean(1) * size
                x, y = np.clip(at.astype(np.int64), 0, size - 1).T
                out[index] = _linear(page[y, x].astype(np.float64))
    return [out[index] for index in range(len(parts))]


def _spread_colours(parts: list[_Part], photo: list[F64]) -> list[tuple[F64, Bool]]:
    """Per part: every vertex's linear colour, and whether any colour reached it."""
    stacked = np.concatenate([p.points for p in parts])
    # The packer splits a vertex wherever the texture is cut: join them by position.
    keys = np.rint((stacked - stacked.min(0)) / 1e-4).astype(np.int64)
    _, joined = np.unique(keys, axis=0, return_inverse=True)
    joined = joined.ravel()
    count = int(joined.max()) + 1
    starts = np.cumsum([0, *(len(p.points) for p in parts)])
    total, weight, edges = np.zeros((count, 3)), np.zeros(count), []
    for part, colour, start in zip(parts, photo, starts, strict=False):
        faces = joined[part.faces + start]
        seen = ~part.empty
        for corner in range(3):
            v = faces[seen, corner]
            weight += np.bincount(v, minlength=count)
            for c in range(3):
                total[:, c] += np.bincount(v, colour[:, c], count)
        unseen = faces[part.empty]
        edges += [unseen[:, [0, 1]], unseen[:, [1, 2]], unseen[:, [2, 0]]]
    links = np.concatenate(edges)
    a, b = np.concatenate([links, links[:, ::-1]]).T
    fixed = weight > 0
    colour = total / np.maximum(weight, 1)[:, None]
    known = fixed.copy()

    def average(use: Bool) -> tuple[F64, F64]:
        source = use[b]
        near = np.bincount(a[source], minlength=count).astype(np.float64)
        summed = np.stack(
            [np.bincount(a[source], colour[b[source], c], count) for c in range(3)], axis=1
        )
        return summed / np.maximum(near, 1)[:, None], near

    # Outwards from the photos, one ring of vertices at a time, then smoothed.
    while True:
        mean, near = average(known)
        fresh = ~known & (near > 0)
        if not fresh.any():
            break
        colour[fresh] = mean[fresh]
        known |= fresh
    for _ in range(SMOOTH):
        mean, near = average(known)
        move = known & ~fixed & (near > 0)
        colour[move] = mean[move]
    return [
        (colour[joined[s : s + len(p.points)]], known[joined[s : s + len(p.points)]])
        for p, s in zip(parts, starts, strict=False)
    ]


def paint(data: bytes) -> tuple[bytes, dict[str, int]]:
    """`data` without a trace of the fill colour, and what was done."""
    glb = _Glb(data)
    asset = glb.document.setdefault("asset", {"version": "2.0"})
    done = {"painted": 0, "dropped": 0}
    if asset.get("extras", {}).get(MARK):
        return data, done
    parts = _parts(glb)
    if not parts:
        return data, done
    images = glb.document.get("images", [])
    unseen = any(p.empty.any() for p in parts)
    colours = _spread_colours(parts, _photo_colours(glb, parts)) if unseen else []
    shapes: dict[int, tuple[int, ...]] = {}
    spots: dict[int, tuple[int, int] | None] = {}
    for index in {p.image for p in parts}:
        page = _page(glb, index)
        shapes[index] = page.shape
        covered = _covered(page.shape[:2], [p for p in parts if p.image == index])
        around = _around(covered)
        filled = _spread_pixels(page, covered)
        np.copyto(filled, page, where=around[..., None])
        page = filled
        low: F64 = np.maximum.reduce([p.low for p in parts if p.image == index])
        spots[index] = _spot(around, low)
        if (spot := spots[index]) is not None:
            page[spot[1] : spot[1] + SPOT, spot[0] : spot[0] + SPOT] = 255
        out = io.BytesIO()
        Image.fromarray(page).save(out, "JPEG", quality=JPEG_QUALITY)
        glb.views[images[index]["bufferView"]] = out.getvalue()
        images[index]["mimeType"] = "image/jpeg"
    for part, (colour, known) in zip(parts, colours, strict=False):
        if not part.empty.any():
            continue
        spot = spots[part.image]
        keep = ~part.empty | (known[part.faces].all(1) & (spot is not None))
        done["dropped"] += int((~keep).sum())
        done["painted"] += int((part.empty & keep).sum())
        kept = part.faces[keep]
        if not len(kept):
            # A primitive must draw something: one triangle of no size.
            kept = np.zeros((1, 3), np.int64)
        kind, code = ("<u2", 5123) if len(part.points) < 65535 else ("<u4", 5125)
        part.primitive["indices"] = glb.add(
            kept.astype(kind).tobytes(),
            componentType=code,
            count=kept.size,
            type="SCALAR",
            target=34963,
        )
        if spot is None or not (part.empty & keep).any():
            continue
        moved = np.unique(part.faces[part.empty & keep])
        _aim(glb, part, moved, spot, shapes[part.image])
        tint = np.ones((len(part.points), 4))
        tint[moved, :3] = colour[moved]
        part.primitive["attributes"]["COLOR_0"] = glb.add(
            np.rint(np.clip(tint, 0, 1) * 65535).astype("<u2").tobytes(),
            componentType=5123,
            normalized=True,
            count=len(tint),
            type="VEC4",
            target=34962,
        )
    asset.setdefault("extras", {})[MARK] = 1
    return glb.pack(), done


def _aim(
    glb: _Glb, part: _Part, vertices: Ints, spot: tuple[int, int], shape: tuple[int, ...]
) -> None:
    """Point these vertices' texture coordinates at the middle of the white spot."""
    index = part.primitive["attributes"]["TEXCOORD_0"]
    entry = _texture(glb.document, part.primitive)
    assert entry is not None
    move = entry.get("extensions", {}).get("KHR_texture_transform", {})
    target = (np.asarray(spot) + SPOT / 2) / [shape[1], shape[0]]
    stored = (target - move.get("offset", [0, 0])) / move.get("scale", [1, 1])
    raw = part.raw
    if raw.dtype.kind != "f":
        if glb.document["accessors"][index].get("normalized"):
            stored = stored * np.iinfo(raw.dtype).max
        stored = np.rint(stored)
        if (stored < 0).any() or (stored > np.iinfo(raw.dtype).max).any():
            raise ValueError("the white spot is outside the stored texture range")
    raw[vertices] = stored.astype(raw.dtype)
    glb.write_rows(index, raw)
    accessor = glb.document["accessors"][index]
    for key in ("min", "max"):
        if key in accessor:
            accessor[key] = getattr(raw, key)(0).tolist()
