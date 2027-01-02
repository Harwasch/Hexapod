"""Write a place's finished model (.glb) as the plain triangles the phone's flight test reads.

    python3 scan_to_bin.py model.glb room.bin
    SIM_SCAN=room.bin SIM_SECONDS=200 swift test -c release --filter simulatedHomes

Little-endian: the number of triangles, then for each three corners (metres, Y up) and three
colours (0xRRGGBB). Reads what the pipeline writes: quantized corners, one photo per material.
"""

import io
import json
import struct
import sys
from pathlib import Path

import numpy as np
from PIL import Image

KINDS = {5120: "i1", 5121: "u1", 5122: "<i2", 5123: "<u2", 5125: "<u4", 5126: "<f4"}
GREY = 0x8A8A86


def main(source: str, target: str) -> None:
    raw = Path(source).read_bytes()
    head = struct.unpack_from("<I", raw, 12)[0]
    doc = json.loads(raw[20 : 20 + head])
    body = raw[28 + head :]

    def values(k: int) -> np.ndarray:
        a = doc["accessors"][k]
        v = doc["bufferViews"][a["bufferView"]]
        kind, n = np.dtype(KINDS[a["componentType"]]), {"SCALAR": 1, "VEC2": 2, "VEC3": 3}[a["type"]]
        at = v.get("byteOffset", 0) + a.get("byteOffset", 0)
        out = np.ndarray((a["count"], n), kind, body, at, (v.get("byteStride", kind.itemsize * n), kind.itemsize))
        if a.get("normalized"):
            return np.maximum(out / np.iinfo(kind).max, -1)
        return out.astype(np.int64 if kind.kind in "iu" else np.float64)

    def own(node: dict) -> np.ndarray:
        if "matrix" in node:
            return np.array(node["matrix"], float).reshape(4, 4).T
        x, y, z, w = node.get("rotation", [0, 0, 0, 1])
        turn = np.array(
            [
                [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
            ]
        )
        out = np.eye(4)
        out[:3, :3] = turn * node.get("scale", [1, 1, 1])
        out[:3, 3] = node.get("translation", [0, 0, 0])
        return out

    photos: dict[int, np.ndarray] = {}

    def colours(part: dict, faces: np.ndarray) -> np.ndarray:
        entry = (
            doc.get("materials", [{}])[part.get("material", 0)].get("pbrMetallicRoughness", {}).get("baseColorTexture")
        )
        if not entry or "TEXCOORD_0" not in part["attributes"]:
            return np.full(faces.shape, GREY, np.uint32)
        texture = doc["textures"][entry["index"]]
        k = texture.get("extensions", {}).get("EXT_texture_webp", texture).get("source")
        if k not in photos:
            v = doc["bufferViews"][doc["images"][k]["bufferView"]]
            at = v.get("byteOffset", 0)
            photos[k] = np.asarray(Image.open(io.BytesIO(body[at : at + v["byteLength"]])).convert("RGB")).astype(
                np.uint32
            )
        photo = photos[k]
        move = entry.get("extensions", {}).get("KHR_texture_transform", {})
        uv = values(part["attributes"]["TEXCOORD_0"]) * move.get("scale", [1, 1]) + move.get("offset", [0, 0])
        size = np.array([photo.shape[1], photo.shape[0]])
        x, y = np.clip((np.clip(uv, 0, 1) * size).astype(int), 0, size - 1).T
        flat = photo[y, x]
        return (flat[:, 0] << 16 | flat[:, 1] << 8 | flat[:, 2])[faces].astype(np.uint32)

    corners, paint = [], []

    def visit(k: int, above: np.ndarray) -> None:
        node = doc["nodes"][k]
        world = above @ own(node)
        for part in doc["meshes"][node["mesh"]]["primitives"] if "mesh" in node else []:
            if part.get("mode", 4) != 4:
                continue
            points = values(part["attributes"]["POSITION"]) @ world[:3, :3].T + world[:3, 3]
            order = values(part["indices"])[:, 0] if "indices" in part else np.arange(len(points))
            faces = order[: len(order) // 3 * 3].reshape(-1, 3).astype(np.int64)
            corners.append(points[faces])
            paint.append(colours(part, faces))
        for child in node.get("children", []):
            visit(child, world)

    for k in doc["scenes"][doc.get("scene", 0)]["nodes"]:
        visit(k, np.eye(4))
    where, what = np.concatenate(corners), np.concatenate(paint)
    record = np.zeros(len(where), [("p", "<f4", (3, 3)), ("c", "<u4", 3)])
    record["p"], record["c"] = where, what
    with open(target, "wb") as out:
        out.write(struct.pack("<I", len(record)) + record.tobytes())
    low, high = where.reshape(-1, 3).min(0), where.reshape(-1, 3).max(0)
    print(f"{len(record)} triangles, {np.round(high - low, 2)} m")


if __name__ == "__main__":
    main(*sys.argv[1:])
