"""Read visible scene previews in place coordinates, excluding held evidence before I/O."""

import asyncio
import io
import json
import struct
from collections.abc import Awaitable, Callable

import cv2
import numpy as np
from PIL import Image
from scipy.spatial import cKDTree  # type: ignore[import-untyped]
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from change.support import placed_chunk
from draw.build import surface
from draw.contract import Camera
from draw.frames import Frame, Row, millis
from register.mesh import Mesh, checkpoint

Read = Callable[[int], Awaitable[bytes]]


def keyframe(row: Row, data: bytes) -> Frame:
    magic, w, h, fx, fy, cx, cy = struct.unpack_from("<4sHH4f", data)
    if magic != b"T2KF":
        raise ValueError("expected keyframe")
    mm = np.frombuffer(data, "<u2", w * h, 24).reshape(h, w)
    jpeg = data[24 + 2 * w * h :]
    with Image.open(io.BytesIO(jpeg), formats=["JPEG"]) as image:
        width, height = image.size
    camera = Camera.from_pose7(
        row["pose"],
        width=width,
        height=height,
        fx=fx * width,
        fy=fy * height,
        cx=cx * width,
        cy=cy * height,
    )
    stamp = row.get("deviceMs") or row.get("receivedMs") or millis(row["createdAt"])
    return Frame(
        row["evidenceRefs"][0],
        stamp,
        np.empty((0, 0, 3), np.uint8),  # encoded until needed
        camera,
        mm.astype("f") / 1000 if mm.any() else None,
        jpeg=jpeg,
    )


def atlas(parts: list[Mesh]) -> Mesh | None:
    if not parts:
        return None
    # Tile the images in a single OpenCV texture, including a border for bilinear taps.
    width = max(p.texture.shape[1] for p in parts) + 2
    height = max(p.texture.shape[0] for p in parts) + 2
    cols = max(1, round((len(parts) * height / width) ** 0.5))
    rows = (len(parts) + cols - 1) // cols
    texture = np.zeros((rows * height, cols * width, 3), np.uint8)
    uv = []
    for i, part in enumerate(parts):
        checkpoint()
        x, y = i % cols * width, i // cols * height
        h, w = part.texture.shape[:2]
        texture[y : y + h + 2, x : x + w + 2] = np.pad(
            part.texture, ((1, 1), (1, 1), (0, 0)), mode="edge"
        )
        uv.append(part.uv + np.array([x + 1, y + 1], np.float32))
    return Mesh(np.concatenate([p.triangles for p in parts]), np.concatenate(uv), texture)


def photo_mesh(row: Row, data: bytes) -> list[Mesh]:
    """The pipeline's single-level gltfpack GLBs (mesh_lods, paint_gaps)."""
    magic, version, _, length, kind = struct.unpack_from("<4sIII4s", data)
    if (magic, version, kind) != (b"glTF", 2, b"JSON"):
        raise ValueError("expected GLB")
    doc = json.loads(data[20 : 20 + length])
    blob = memoryview(data)[28 + length :]

    def view(i: int) -> memoryview:
        v = doc["bufferViews"][i]
        start = v.get("byteOffset", 0)
        return blob[start : start + v["byteLength"]]

    def values(i: int) -> np.ndarray:
        a = doc["accessors"][i]
        v = a["bufferView"]
        dtype = np.dtype(
            {5120: "i1", 5121: "u1", 5122: "<i2", 5123: "<u2", 5125: "<u4", 5126: "<f4"}[
                a["componentType"]
            ]
        )
        n = {"SCALAR": 1, "VEC2": 2, "VEC3": 3}[a["type"]]
        stride = doc["bufferViews"][v].get("byteStride", n * dtype.itemsize)
        raw = np.ndarray(
            (a["count"], n), dtype, view(v), a.get("byteOffset", 0), (stride, dtype.itemsize)
        )
        if a.get("normalized"):
            return np.maximum(-1, raw.astype("f") / np.iinfo(dtype).max)
        return raw

    parts = []
    pose = row["pose"]
    turn = Rotation.from_quat(pose[3:])
    for node in doc["nodes"]:
        checkpoint()
        if "mesh" not in node:
            continue
        matrix = np.eye(4)
        if "matrix" in node:
            matrix = np.array(node["matrix"]).reshape(4, 4).T
        else:
            matrix[:3, :3] = Rotation.from_quat(
                node.get("rotation", [0, 0, 0, 1])
            ).as_matrix() * node.get("scale", 1)
            matrix[:3, 3] = node.get("translation", 0)
        for p in doc["meshes"][node["mesh"]]["primitives"]:
            attr = p["attributes"]
            tex = doc["materials"][p["material"]]["pbrMetallicRoughness"]["baseColorTexture"]
            source = doc["textures"][tex["index"]]["source"]
            with Image.open(io.BytesIO(view(doc["images"][source]["bufferView"]))) as im:
                rgb = np.asarray(im.convert("RGB"))
            transform = tex.get("extensions", {}).get("KHR_texture_transform", {})
            uv = values(attr["TEXCOORD_0"]) * transform.get("scale", 1) + transform.get("offset", 0)
            uv = uv * rgb.shape[1::-1] - 0.5
            xyz = values(attr["POSITION"]) @ matrix[:3, :3].T + matrix[:3, 3]
            world = turn.apply(xyz) + pose[:3]
            indices = values(p["indices"]) if "indices" in p else np.arange(len(xyz))
            faces = indices.reshape(-1, 3)
            parts.append(Mesh(world[faces].astype("f"), uv[faces].astype("f"), rgb))
    return parts


def fused(patches: list[tuple[Row, bytes]], scans: list[Frame]) -> Mesh | None:
    triangles, colors = [], []
    for row, data in patches:
        checkpoint()
        chunk = placed_chunk(data, row["pose"])
        xyz = np.asarray(chunk.values, np.float32).reshape(-1, 3)
        faces = np.asarray(chunk.indices).reshape(-1, 3)
        triangles.append(xyz[faces])
        color = [(chunk.color >> shift) & 255 for shift in (16, 8, 0)]
        colors.append(np.broadcast_to(color, (len(faces), 3)))
    if not triangles:
        return None
    tris = np.concatenate(triangles)
    texture = np.zeros(((len(tris) + 1023) // 1024, 1024, 3), np.uint8)
    rgb = texture.reshape(-1, 3)[: len(tris)]
    rgb[:] = np.concatenate(colors)
    # TSDF chunks carry no colour. Borrow only from spatially adjacent scan samples.
    bare = ~rgb.any(1)
    if bare.any():
        points, pixels = [], []
        for f in scans:
            checkpoint()
            if f.depth is not None:
                points.append(surface(f.camera, f.depth))
                pixels.append(
                    cv2.resize(
                        f.thumbnail, f.depth.shape[::-1], interpolation=cv2.INTER_NEAREST_EXACT
                    )[f.depth > 0]
                )
        if points:
            tree = cKDTree(np.concatenate(points))
            colors_rgb = np.concatenate(pixels)
            indices = np.flatnonzero(bare)
            for start in range(0, len(indices), 4096):
                checkpoint()
                batch = indices[start : start + 4096]
                _, nearest = tree.query(tris[batch].mean(1))
                rgb[batch] = colors_rgb[nearest]
    i = np.arange(len(tris))
    uv = np.column_stack((i % 1024, i // 1024)).astype("f")
    return Mesh(tris, np.broadcast_to(uv[:, None], (*tris.shape[:2], 2)), texture)


async def previews(rows: list[Row], read: Read) -> list[tuple[Row, bytes]]:
    # A slow download holds only one slot. Keep revision order regardless of arrival.
    items = iter(enumerate(rows))
    results = [b""] * len(rows)

    async def fetch() -> None:
        for i, row in items:
            results[i] = await read(row["version"])

    tasks = [asyncio.create_task(fetch()) for _ in range(min(len(rows), 12))]
    try:
        await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    return list(zip(rows, results, strict=True))


def scene_rows(rows: list[Row], hidden: str | None) -> tuple[list[Row], list[Row], list[Row]]:
    visible = [
        e
        for e in rows
        if e["evidenceRefs"]
        and (
            not hidden or all(hidden not in ref.split(":") for ref in [e["id"], *e["evidenceRefs"]])
        )
    ]
    # Same bounded keyframe window as services.place_frames; order by revision, never HTTP arrival.
    photos = sorted(
        (e for e in visible if e["layer"] == "photo" and e["class"] == "keyframe"),
        key=lambda e: e["version"],
    )[-128:]
    models = [
        e for e in visible if e["layer"] == "real" and e["class"] == "mesh-lod" and not e.get("lod")
    ]
    chunks = [e for e in visible if e["layer"] == "mesh" and e["class"] == "chunk"]
    return photos, models, chunks


async def read_scene(
    rows: list[Row], read: Read, hidden: str | None
) -> tuple[list[Frame], Mesh | None, set[str]]:
    photos, models, chunks = scene_rows(rows, hidden)
    sources = {e["evidenceRefs"][0] for e in photos + models}
    scans, parts = [], []
    for e, data in await previews(photos + models, read):
        if e["layer"] == "photo":
            scans.append(await asyncio.to_thread(keyframe, e, data))
        else:
            parts.extend(await asyncio.to_thread(photo_mesh, e, data))
    if parts or not chunks:
        return scans, await asyncio.to_thread(atlas, parts), sources
    sources.update(e["evidenceRefs"][0] for e in chunks)
    return scans, await asyncio.to_thread(fused, await previews(chunks, read), scans), sources
