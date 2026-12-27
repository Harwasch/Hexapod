"""A place's photo keyframes, split once and for all into training and held-out.

The judge scores a proposal on held-out cameras, so a builder must never see one: not
in a listing, not through a link, not by guessing an id. The split is a pure function
of the stored keyframe bytes (SHA-256, first byte % 4 == 0 is held, a quarter of the
frames), computed in the database, so it is the same on every API machine, survives
restarts, and puts a frame republished byte for byte under another id on the same side.
It follows the runner's rule (`tools/live/agent/evidence.py` `Window.split`), which
hashes decoded pixels instead; decoded pixels depend on the machine's JPEG decoder, so
the API hashes bytes and the two can disagree on a frame (see docs/mcp-tools.md).

Links are presigned GETs on the private bucket under `scenes/<place>/mcp/`, 15 minutes.
"""

import io
import struct
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from PIL import Image
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.base import utcnow
from app.models.scene import ScenePreview
from app.schemas import scene as s
from app.services.errors import ConflictError, NotFoundError
from app.services.scene_history import visible_elements
from app.storage import ObjectStorage

#: The runner's window: the newest 128 keyframes.
WINDOW = 128
LINK_SECONDS = 15 * 60
_HEADER = struct.Struct("<4sHH4f")


@dataclass(frozen=True)
class Frame:
    id: str
    version: int
    pose: list[float]
    created_at: datetime
    held: bool


def prefix(scene_id: UUID) -> str:
    return f"scenes/{scene_id}/mcp/"


def signed(storage: ObjectStorage, scene_id: UUID, key: str) -> str:
    """A 15-minute GET link, only ever for an object under the place's own MCP prefix."""
    if not key.startswith(prefix(scene_id)) or ".." in key:
        raise ValueError("link outside the place")
    return storage.presign_get(key, expires_in=LINK_SECONDS)


def frames(db: Session, scene_id: UUID) -> list[Frame]:
    """The newest `WINDOW` visible keyframes with stored pixels, oldest first."""
    now = utcnow()
    rows = sorted(
        visible_elements(db, scene_id, now, now, layer="photo", class_name="keyframe"),
        key=lambda e: e.version,
    )[-WINDOW:]
    digests: dict[int, bytes] = {
        version: bytes(digest)
        for version, digest in db.execute(
            select(ScenePreview.version, func.sha256(ScenePreview.content)).where(
                ScenePreview.scene_id == scene_id,
                ScenePreview.version.in_([e.version for e in rows]),
            )
        ).tuples()
    }
    return [
        Frame(e.id, e.version, list(e.pose), e.created_at, digests[e.version][0] % 4 == 0)
        for e in rows
        if e.version in digests
    ]


def training(db: Session, scene_id: UUID) -> list[Frame]:
    return [f for f in frames(db, scene_id) if not f.held]


def training_frame(db: Session, scene_id: UUID, frame_id: str) -> Frame:
    """A training frame by id. A held-out id answers exactly like one that does not exist."""
    for frame in training(db, scene_id):
        if frame.id == frame_id:
            return frame
    raise NotFoundError("frame", frame_id)


def _put_once(storage: ObjectStorage, key: str, data: bytes, content_type: str) -> None:
    if storage.head_object(key) is None:
        storage.put_object(key, data, content_type)


def frame_links(
    db: Session, storage: ObjectStorage, scene_id: UUID, frame: Frame
) -> dict[str, Any]:
    """Image, depth grid, intrinsics and pose of one training frame."""
    if frame.held:  # Only `training_frame` hands frames here; keep the guard anyway.
        raise NotFoundError("frame", frame.id)
    # Deferred: the scene routes import this module's callers.
    from app.api.v1.scenes import preview_pixels, visible_preview

    blob = preview_pixels(db, visible_preview(db, scene_id, frame.version))
    if len(blob) < _HEADER.size or blob[:4] != b"T2KF":
        raise ConflictError("This frame is not a stored camera keyframe", code="frame_format")
    _, w, h, *k = _HEADER.unpack_from(blob)
    start = _HEADER.size + 2 * w * h
    jpeg = blob[start:]
    with Image.open(io.BytesIO(jpeg), formats=["JPEG"]) as image:
        width, height = image.size
    base = f"{prefix(scene_id)}frames/{frame.version}/"
    _put_once(storage, base + "image.jpg", jpeg, "image/jpeg")
    _put_once(storage, base + "depth.u16", blob[_HEADER.size : start], "application/octet-stream")
    return {
        "id": frame.id,
        "pose": frame.pose,
        "createdAt": frame.created_at.isoformat(),
        "image": {
            "url": signed(storage, scene_id, base + "image.jpg"),
            "width": width,
            "height": height,
        },
        "depth": {
            "url": signed(storage, scene_id, base + "depth.u16"),
            "width": w,
            "height": h,
            "format": "uint16 little-endian millimetres, row-major, 0 = no depth",
        },
        "intrinsics": {
            "normalized": list(k),
            "pixels": [k[0] * width, k[1] * height, k[2] * width, k[3] * height],
            "order": "fx fy cx cy",
        },
        "expiresInSeconds": LINK_SECONDS,
    }


def photo_mesh(
    db: Session, storage: ObjectStorage, scene_id: UUID, lod: int | None
) -> dict[str, Any]:
    """The scan's textured photo mesh levels; a link to one GLB (the coarsest by default)."""
    from app.api.v1.scenes import visible_preview
    from app.services.place_transfer import MESH_CLASS, MESH_LAYER

    now = utcnow()
    levels: list[s.ElementRead] = sorted(
        visible_elements(db, scene_id, now, now, layer=MESH_LAYER, class_name=MESH_CLASS),
        key=lambda e: (e.lod or 0, e.id),
    )
    if not levels:
        raise NotFoundError("photo mesh", scene_id)
    chosen = next((e for e in levels if (e.lod or 0) == (lod or 0)), None)
    if chosen is None:
        raise NotFoundError("photo mesh level", lod)
    key = f"{prefix(scene_id)}mesh/{chosen.version}.glb"
    if storage.head_object(key) is None:
        storage.put_object(
            key, visible_preview(db, scene_id, chosen.version).content, "model/gltf-binary"
        )
    return {
        "levels": [
            {
                "id": e.id,
                "lod": e.lod or 0,
                "triangles": e.triangles,
                "pose": e.pose,
                "bounds": e.bounds,
            }
            for e in levels
        ],
        "level": {"id": chosen.id, "lod": chosen.lod or 0, "url": signed(storage, scene_id, key)},
        "format": "GLB in the scan's capture frame; `pose` places it in the place frame",
        "expiresInSeconds": LINK_SECONDS,
    }
