"""Coarse-first reads of a place: a decimated whole-place mesh and small photos.

Levels are derived on request from the persisted `mesh`/`chunk` elements (v1
mesh packets in preview bytes, see tools/live buildup) and cached in process by
scene revision, so the stored evidence stays the only source of truth. Each
level is concatenated v1 mesh add packets in place coordinates, each packet at
most 65535 vertices, the shape the web viewer's lod.ts reads.
"""

import io
import struct
from collections import OrderedDict
from datetime import datetime
from threading import Lock
from uuid import UUID

import numpy as np
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.scene import ScenePreview
from app.schemas import scene as s
from app.services.relocalize import Array, apply, matrix
from app.services.scene_history import visible_elements

COARSE_TRIANGLES = 50_000
FULL_TRIANGLES = 1_000_000
PHOTO_MAX = 320
LEVELS = (COARSE_TRIANGLES, FULL_TRIANGLES)
Chunk = tuple[int, int, Array, Array]  # anchor, colour, vertices (n, 3), triangles (m, 3)
_cache: OrderedDict[tuple[UUID, tuple[int, ...], int], tuple[int, bytes]] = OrderedDict()
_lock = Lock()


def chunks(db: Session, scene_id: UUID, elements: list[s.ElementRead]) -> list[Chunk]:
    found = []
    by_version = {e.version: e for e in elements}
    if not by_version:
        return []
    previews = (
        select(ScenePreview)
        .where(ScenePreview.scene_id == scene_id, ScenePreview.version.in_(by_version.keys()))
        .order_by(ScenePreview.version)
    )
    for row in db.scalars(previews):
        element = by_version[row.version]
        try:
            version, kind, _ = struct.unpack_from("<BBQ", row.content)
            anchor, colour, n, count = struct.unpack_from("<IIHH", row.content, 10)
            if version != 1 or kind not in (1, 2) or count % 3:
                continue
            xyz = np.frombuffer(row.content, "<f4", 3 * n, 22).reshape(n, 3).astype(float)
            tris = np.frombuffer(row.content, "<u2", count, 22 + 12 * n).reshape(-1, 3)
        except (struct.error, ValueError):
            continue
        if not len(tris) or tris.max() >= n or not np.isfinite(xyz).all():
            continue
        found.append((anchor, colour, apply(matrix(element.pose), xyz), tris.astype(np.int64)))
    return found


def cluster(xyz: Array, tris: Array, cell: float) -> tuple[Array, Array]:
    """Vertex clustering: merge vertices per voxel, drop collapsed triangles."""
    keys = np.floor(xyz / cell).astype(np.int64)
    _, first, inverse = np.unique(keys, axis=0, return_index=True, return_inverse=True)
    inverse = inverse.ravel()
    sums = np.zeros((len(first), 3))
    np.add.at(sums, inverse, xyz)
    merged = sums / np.bincount(inverse)[:, None]
    mapped = inverse[tris]
    keep = (
        (mapped[:, 0] != mapped[:, 1])
        & (mapped[:, 1] != mapped[:, 2])
        & (mapped[:, 0] != mapped[:, 2])
    )
    mapped = np.unique(np.sort(mapped[keep], axis=1), axis=0) if keep.any() else mapped[:0]
    used, remap = np.unique(mapped, return_inverse=True)
    return merged[used], remap.reshape(-1, 3)


def decimate(parts: list[Chunk], budget: int) -> list[Chunk]:
    total = sum(len(t) for *_, t in parts)
    if total <= budget:
        return parts
    cell = 0.02
    while True:
        out = [(a, c, *cluster(v, t, cell)) for a, c, v, t in parts]
        out = [p for p in out if len(p[3])]
        if sum(len(p[3]) for p in out) <= budget or cell > 5:
            return out
        cell *= 1.5


def packets(parts: list[Chunk]) -> bytes:
    body = bytearray()
    for anchor, colour, xyz, tris in parts:
        # Split anything past the u16 vertex range into independent packets.
        for start in range(0, len(tris), 21_000):
            piece = tris[start : start + 21_000]
            used, local = np.unique(piece, return_inverse=True)
            vertices = xyz[used].astype("<f4")
            body += struct.pack("<BBQIIHH", 1, 1, 0, anchor, colour, len(used), local.size)
            body += vertices.tobytes() + local.astype("<u2").tobytes()
    return bytes(body)


def levels(db: Session, scene_id: UUID, indices: range, now: datetime) -> list[tuple[int, bytes]]:
    # Deletion, restoration and validity boundaries can change membership
    # without a new scene version. Cache by the actual immutable inputs.
    elements = [
        e
        for e in visible_elements(db, scene_id, now, now)
        if e.layer == "mesh" and e.class_name == "chunk"
    ]
    versions = tuple(e.version for e in elements)
    source = None
    results = []
    for index in indices:
        key = (scene_id, versions, index)
        with _lock:
            result = _cache.get(key)
            if result is not None:
                _cache.move_to_end(key)
        if result is None:
            if source is None:
                source = chunks(db, scene_id, elements)
            parts = decimate(source, LEVELS[index])
            result = (sum(len(p[3]) for p in parts), packets(parts))
            with _lock:
                _cache[key] = result
                while len(_cache) > 16:
                    _cache.popitem(last=False)
        results.append(result)
    return results


def manifest(db: Session, scene_id: UUID, version: int, now: datetime) -> s.LodManifest:
    mesh = []
    previous = -1
    for index, (triangles, _) in enumerate(levels(db, scene_id, range(len(LEVELS)), now)):
        if triangles and triangles != previous:
            mesh.append(s.LodLevel(level=index, triangles=triangles, path=f"/lod/mesh/{index}"))
        previous = triangles
    return s.LodManifest(version=version, mesh=mesh, photo_max=PHOTO_MAX)


def small_keyframe(patch: bytes, longest: int) -> bytes:
    """The same T2KF keyframe with its JPEG reduced to `longest` pixels.

    Intrinsics are normalized to the image size, so the header stays valid.
    Anything that is not a T2KF keyframe is returned unchanged.
    """
    try:
        tag, w, h = struct.unpack_from("<4sHH", patch)
        if tag != b"T2KF":
            return patch
        head = 24 + 2 * w * h
        with Image.open(io.BytesIO(patch[head:]), formats=["JPEG"]) as image:
            if max(image.size) <= longest:
                return patch
            image.thumbnail((longest, longest))
            buffer = io.BytesIO()
            image.convert("RGB").save(buffer, "JPEG", quality=80)
        return patch[:head] + buffer.getvalue()
    except (struct.error, OSError, Image.DecompressionBombError):
        return patch
