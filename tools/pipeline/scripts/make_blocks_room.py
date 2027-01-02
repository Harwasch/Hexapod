"""A made-up furnished room as one textured GLB, to try `detail_blocks.py` without a scan.

`python -m scripts.make_blocks_room room.glb --density 6 --step 0.02`
"""

from __future__ import annotations

import argparse
import io
import json
import struct
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
from PIL import Image, ImageDraw

F64 = npt.NDArray[np.float64]

#: Corner, first side, second side (metres, Y up) and color. Sides run anticlockwise.
Panel = tuple[
    tuple[float, float, float],
    tuple[float, float, float],
    tuple[float, float, float],
    tuple[int, int, int],
]


def _crate(x: float, y: float, z: float, w: float, h: float, d: float, color: Any) -> list[Panel]:
    return [
        ((x, y, z + d), (w, 0, 0), (0, h, 0), color),
        ((x + w, y, z), (-w, 0, 0), (0, h, 0), color),
        ((x, y, z), (0, 0, d), (0, h, 0), color),
        ((x + w, y, z + d), (0, 0, -d), (0, h, 0), color),
        ((x, y + h, z + d), (w, 0, 0), (0, 0, -d), color),
        ((x, y, z), (w, 0, 0), (0, 0, d), color),
    ]


def panels() -> list[Panel]:
    w, h, d = 6.0, 2.6, 4.0
    room: list[Panel] = [
        ((0, 0, d), (w, 0, 0), (0, 0, -d), (166, 124, 82)),
        ((0, h, 0), (w, 0, 0), (0, 0, d), (236, 234, 228)),
        ((0, 0, 0), (w, 0, 0), (0, h, 0), (205, 214, 210)),
        ((w, 0, d), (-w, 0, 0), (0, h, 0), (222, 205, 180)),
        ((0, 0, d), (0, 0, -d), (0, h, 0), (214, 196, 196)),
        ((w, 0, 0), (0, 0, d), (0, h, 0), (190, 200, 220)),
    ]
    room += _crate(2.0, 0.7, 1.4, 1.8, 0.05, 0.9, (120, 74, 46))
    for x in (2.05, 3.7):
        for z in (1.45, 2.2):
            room += _crate(x, 0, z, 0.05, 0.7, 0.05, (60, 48, 40))
    room += _crate(2.5, 0.75, 1.6, 0.25, 0.18, 0.2, (196, 60, 52))
    room += _crate(0.1, 0, 0.3, 0.4, 1.9, 1.2, (70, 96, 88))
    return room


def _paint(image: Image.Image, color: tuple[int, int, int], text: str, density: float) -> None:
    """Lines every 10 cm, fine lines every cm in one corner, and writing to judge by eye."""
    draw = ImageDraw.Draw(image)
    rng = np.random.default_rng(list(text.encode()))
    grain = rng.integers(-9, 10, (image.height, image.width, 1))
    image.paste(Image.fromarray(np.clip(np.array(color) + grain, 0, 255).astype(np.uint8)))
    dark = tuple(c // 2 for c in color)
    for step, span in ((10 * density, 1.0), (density, 0.25)):
        for at in np.arange(0, image.width * span, step):
            draw.line([(at, 0), (at, image.height * span)], dark)
        for at in np.arange(0, image.height * span, step):
            draw.line([(0, at), (image.width * span, at)], dark)
    draw.text((image.width * 0.35, image.height * 0.4), text, dark, font_size=max(8, density * 6))


def build(density: float = 6.0, step: float = 0.02, page: int = 4096, patch: float = 0.6) -> bytes:
    """The room at `density` pixels a centimetre, triangles `step` metres long."""
    points: list[F64] = []
    uvs: list[F64] = []
    faces: list[npt.NDArray[np.int64]] = []
    homes: list[int] = []
    pages = [Image.new("RGB", (page, page))]
    x = y = row = start = 0
    for number, (corner, along, up, color) in enumerate(panels()):
        a, b = np.array(along, float), np.array(up, float)
        size = np.array([np.linalg.norm(a), np.linalg.norm(b)])
        normal = np.cross(a, b) / size.prod()
        parts = np.maximum(np.ceil(size / patch), 1).astype(int)
        for i in range(parts[0]):
            for j in range(parts[1]):
                span = size / parts
                pixels = np.maximum(np.ceil(span * 100 * density).astype(int), 2)
                if x + pixels[0] + 4 > page:
                    x, y, row = 0, y + row, 0
                if y + pixels[1] + 4 > page:
                    pages.append(Image.new("RGB", (page, page)))
                    x = y = row = 0
                picture = Image.new("RGB", (int(pixels[0]), int(pixels[1])))
                _paint(picture, color, f"{number}-{i}-{j}", density)
                pages[-1].paste(picture, (x + 2, y + 2))
                many = np.maximum(np.ceil(span / step).astype(int), 1)
                s, t = np.meshgrid(*(np.linspace(0, 1, n + 1) for n in many), indexing="ij")
                u, v = (i + s.ravel()) / parts[0], (j + t.ravel()) / parts[1]
                place = np.array(corner) + u[:, None] * a + v[:, None] * b
                # Gentle bumps that vanish on panel edges, so panels still meet.
                bump = 0.006 * np.sin(9 * u * size[0]) * np.sin(7 * v * size[1])
                bump *= np.clip(16 * u * (1 - u) * v * (1 - v), 0, 1)
                points.append(place + bump[:, None] * normal)
                uvs.append(
                    np.stack(
                        [x + 2 + s.ravel() * pixels[0], y + 2 + (1 - t.ravel()) * pixels[1]], 1
                    )
                    / page
                )
                index = start + np.arange(len(u)).reshape(s.shape)
                p, q, r, o = index[:-1, :-1], index[1:, :-1], index[1:, 1:], index[:-1, 1:]
                faces.append(
                    np.concatenate(
                        [
                            np.stack([p, q, r], -1).reshape(-1, 3),
                            np.stack([p, r, o], -1).reshape(-1, 3),
                        ]
                    )
                )
                homes.append(len(pages) - 1)
                start += len(u)
                x, row = x + int(pixels[0]) + 4, max(row, int(pixels[1]) + 4)
    return _glb(points, uvs, faces, homes, pages)


def _glb(
    points: list[F64],
    uvs: list[F64],
    faces: list[npt.NDArray[np.int64]],
    homes: list[int],
    pages: list[Image.Image],
) -> bytes:
    blob = bytearray()
    views: list[dict[str, int]] = []
    accessors: list[dict[str, Any]] = []

    def view(data: bytes) -> int:
        blob.extend(b"\0" * (-len(blob) % 4))
        views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(data)})
        blob.extend(data)
        return len(views) - 1

    def accessor(rows: npt.NDArray[Any], kind: int, name: str, **more: Any) -> int:
        accessors.append(
            {
                "bufferView": view(rows.tobytes()),
                "componentType": kind,
                "type": name,
                "count": rows.size if name == "SCALAR" else len(rows),
                **more,
            }
        )
        return len(accessors) - 1

    place = np.concatenate(points).astype("<f4")
    shared = {
        "POSITION": accessor(
            place, 5126, "VEC3", min=place.min(0).tolist(), max=place.max(0).tolist()
        ),
        "TEXCOORD_0": accessor(np.concatenate(uvs).astype("<f4"), 5126, "VEC2"),
    }
    images, primitives = [], []
    for number, page in enumerate(pages):
        store = io.BytesIO()
        page.save(store, "JPEG", quality=92)
        images.append({"bufferView": view(store.getvalue()), "mimeType": "image/jpeg"})
        mine = [f for f, home in zip(faces, homes, strict=True) if home == number]
        primitives.append(
            {
                "attributes": shared,
                "indices": accessor(np.concatenate(mine).astype("<u4").reshape(-1), 5125, "SCALAR"),
                "material": number,
            }
        )
    blob.extend(b"\0" * (-len(blob) % 4))
    count = range(len(pages))
    text = json.dumps(
        {
            "asset": {"version": "2.0"},
            "scene": 0,
            "scenes": [{"nodes": [0]}],
            "nodes": [{"mesh": 0}],
            "meshes": [{"primitives": primitives}],
            "materials": [
                {"pbrMetallicRoughness": {"baseColorTexture": {"index": i}, "metallicFactor": 0}}
                for i in count
            ],
            "textures": [{"source": i} for i in count],
            "images": images,
            "accessors": accessors,
            "bufferViews": views,
            "buffers": [{"byteLength": len(blob)}],
        }
    ).encode()
    text += b" " * (-len(text) % 4)
    return (
        struct.pack("<4sII", b"glTF", 2, 28 + len(text) + len(blob))
        + struct.pack("<I4s", len(text), b"JSON")
        + text
        + struct.pack("<I4s", len(blob), b"BIN\0")
        + bytes(blob)
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path)
    parser.add_argument("--density", type=float, default=6.0, help="pixels per centimetre")
    parser.add_argument("--step", type=float, default=0.02, help="triangle side, metres")
    parser.add_argument("--patch", type=float, default=0.6, help="patch side, metres")
    given = parser.parse_args()
    given.target.write_bytes(build(given.density, given.step, patch=given.patch))


if __name__ == "__main__":
    main()
