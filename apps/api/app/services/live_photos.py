"""Sharp phone photos become keyframes of the place while the scan is still recording.

The phone uploads a photo with its pose and lens in one live segment and that frame's
LiDAR depth in another (`bundle_segments`). Whichever completes last makes the pair whole:
the photo and depth are written as one T2KF keyframe, which the web app and the live
builders already read. The keyframes cut from the 0.9 Mbit/s live video stay for phones
and links that send no photos.

Best effort. The segments remain the archive's own bytes, so nothing is lost when a
photo cannot be placed.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import logging
import re
import struct
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Any

import aiohttp
import numpy as np
from livekit import api
from livekit.protocol.models import DataPacket
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.models import BundleSegment
from app.models.base import utcnow
from app.models.scene import Revision, SceneScan
from app.schemas import scene as s
from app.services import bundle_segments, keyframes, live_build, worker_wake
from app.services.errors import ConflictError
from app.services.relocalize import Array, apply, matrix, pose_of
from app.storage import ObjectStorage

logger = logging.getLogger(__name__)

#: Longest edge of the stored photo. The 4K original stays in its segment for the build.
MAX_EDGE = 1600
QUALITY = 86
#: The T2KF depth grid's limit.
GRID = (160, 120)
PHOTO = re.compile(r"photo_([0-9]{8})\.jpg")
NEAR_M, FAR_M = 0.15, 10.0


def element_id(sensor: uuid.UUID, index: int) -> str:
    return f"kf:{sensor}:p{index:08d}"


def member(storage: ObjectStorage, segment: BundleSegment, name: str) -> bytes | None:
    """One member's bytes, by a ranged read: the segment lists its members in order."""
    offset = 0
    for item in segment.members:
        size = int(item["bytes"])
        if item["path"] == name:
            data = storage.get_object_range(segment.storage_key, offset + 512, size)
            return data if len(data) == size else None
        offset += 512 + -(-size // 512) * 512
    return None


def depth_grid(depth: bytes, confidence: bytes, ref: dict[str, Any]) -> Array:
    """The frame's LiDAR depth in mm, at most 160 x 120, 0 where it is not trusted."""
    from app.worker.pipeline_bridge import phone_depth

    w, h = int(ref["width"]), int(ref["height"])
    with tempfile.TemporaryDirectory() as folder:
        paths = []
        for key, data in (("file", depth), ("confidence", confidence)):
            path = Path(folder) / ("plane_" + key + Path(str(ref[key])).suffix)
            path.write_bytes(data)
            paths.append(path)
        metres = phone_depth.metres(paths[0], w, h)
        trust = np.frombuffer(phone_depth.plane(paths[1], w, h, confidence=True), np.uint8).reshape(
            h, w
        )
    # Whole samples, never averages: a mean across an edge invents a point in the air.
    gw, gh = min(w, GRID[0]), min(h, GRID[1])
    y = ((np.arange(gh) + 0.5) * h / gh).astype(int)
    x = ((np.arange(gw) + 0.5) * w / gw).astype(int)
    z = np.nan_to_num(metres[np.ix_(y, x)], nan=0.0, posinf=0.0, neginf=0.0)
    keep = (z >= NEAR_M) & (z <= FAR_M) & (trust[np.ix_(y, x)] >= 1)
    return np.asarray(np.where(keep, np.round(z * 1000), 0).astype("<u2"))


def lens(frame: dict[str, Any]) -> tuple[float, float, float, float]:
    k = np.asarray(frame["intrinsics"], float).reshape(3, 3)
    w, h = float(frame["imageWidth"]), float(frame["imageHeight"])
    return float(k[0, 0] / w), float(k[1, 1] / h), float(k[0, 2] / w), float(k[1, 2] / h)


def camera(frame: dict[str, Any]) -> Array:
    pose = np.asarray(frame["transform"], float).reshape(4, 4)
    turn = pose[:3, :3]
    if (
        not np.isfinite(pose).all()
        or np.abs(pose[:3, 3]).max() > 2000
        or not np.allclose(turn @ turn.T, np.eye(3), atol=1e-2)
        or np.linalg.det(turn) < 0
    ):
        raise ValueError("invalid pose")
    return pose


def shrink(jpeg: bytes, size: tuple[int, int]) -> bytes:
    with Image.open(io.BytesIO(jpeg), formats=["JPEG"]) as image:
        if image.size != size or max(size) > 4096 or image.mode != "RGB":
            raise ValueError("photo is not the frame's own image")
        # Decode at a fraction of 4K where that still covers the target.
        image.draft("RGB", (MAX_EDGE, MAX_EDGE))
        image.thumbnail((MAX_EDGE, MAX_EDGE), Image.Resampling.LANCZOS)
        out = io.BytesIO()
        image.save(out, "JPEG", quality=QUALITY)
    return keyframes.mark(out.getvalue())


def surface(grid: Array, k: tuple[float, float, float, float]) -> Array:
    h, w = grid.shape
    y, x = np.nonzero(grid)
    z = grid[y, x] / 1000
    u, v = (x + 0.5) / w, (y + 0.5) / h
    return np.column_stack(((u - k[2]) * z / k[0], (k[3] - v) * z / k[1], -z))


def patch(sidecar: bytes, jpeg: bytes, depth: bytes, confidence: bytes) -> tuple[Array, bytes]:
    """The camera pose in the scan's frame, and the T2KF keyframe."""
    meta = json.loads(sidecar)
    frame = meta["frame"]
    if meta["sha256"] != hashlib.sha256(jpeg).hexdigest() or frame["trackingState"] != "normal":
        raise ValueError("photo does not match its frame")
    k = lens(frame)
    if not (min(k[:2]) >= 0.1 and max(k[:2]) <= 10 and min(k[2:]) >= 0 and max(k[2:]) <= 1):
        raise ValueError("invalid lens")
    grid = depth_grid(depth, confidence, frame["depth"])
    if not grid.any():
        raise ValueError("no usable depth")
    small = shrink(jpeg, (int(frame["imageWidth"]), int(frame["imageHeight"])))
    head = struct.pack("<4sHH4f", b"T2KF", grid.shape[1], grid.shape[0], *k)
    return camera(frame), head + grid.tobytes() + small


def ready(
    db: Session, storage: ObjectStorage, scan: SceneScan, done: BundleSegment
) -> list[tuple[int, BundleSegment, bytes, BundleSegment, str, str]]:
    """The photos that `done` completes: index, photo segment, sidecar, depth segment, names."""
    segments = bundle_segments.complete(db, scan.id, done.device_hash)
    holder = {
        item["path"]: seg
        for seg in segments
        if not bundle_segments.is_photo(seg)
        for item in seg.members
    }
    if bundle_segments.is_photo(done):
        photos = [done]
    else:
        # Frame files carry the frame's index, so only photos of these frames can match.
        mine = {i["path"].partition("_")[2][:8] for i in done.members}
        photos = [
            seg
            for seg in segments
            if bundle_segments.is_photo(seg) and seg.members[0]["path"][6:14] in mine
        ]
    out = []
    for photo in photos:
        found = PHOTO.fullmatch(photo.members[0]["path"])
        sidecar = member(storage, photo, photo.members[1]["path"]) if found else None
        if not found or sidecar is None:
            continue
        ref = json.loads(sidecar)["frame"]["depth"]
        a, b = holder.get(ref["file"]), holder.get(ref["confidence"])
        if a is None or a is not b:
            continue
        out.append((int(found[1]), photo, sidecar, a, str(ref["file"]), str(ref["confidence"])))
    return out


def ingest(db: Session, storage: ObjectStorage, segment_id: uuid.UUID) -> list[dict[str, Any]]:
    """Publish what this finished segment completes. Returns the viewers' deltas; commits."""
    from app.api.v1.scenes import append, scene

    if not bundle_segments.photos_enabled():
        return []
    done = db.get(BundleSegment, segment_id)
    scan = db.get(SceneScan, done.bundle_id) if done else None
    if (
        done is None
        or scan is None
        or scan.sensor_id is None
        or scan.deleted_at is not None
        or scan.result in ("pending", "unregistered")
    ):
        return []
    deltas = []
    for index, photo, sidecar, depths, depth_name, mask_name in ready(db, storage, scan, done):
        key = element_id(scan.sensor_id, index)
        known = select(Revision.version).where(
            Revision.scene_id == scan.scene_id, Revision.element_id == key
        )
        if db.scalar(known.limit(1)) is not None:
            continue
        jpeg = member(storage, photo, photo.members[0]["path"])
        depth = member(storage, depths, depth_name)
        mask = member(storage, depths, mask_name)
        if jpeg is None or depth is None or mask is None:
            continue
        try:
            pose, data = patch(sidecar, jpeg, depth, mask)
        except (ValueError, KeyError, TypeError, OSError, Image.DecompressionBombError) as error:
            logger.warning("Live photo %s skipped: %s", index, type(error).__name__)
            continue
        w, h, *k = struct.unpack_from("<HH4f", data, 4)
        grid = np.frombuffer(data, "<u2", w * h, 24).reshape(h, w)
        # The slow work is done. Only the write holds the place, under its present pose:
        # a scan aligned meanwhile has moved, and its photos go where it is now.
        head = scene(db, scan.scene_id, lock=True)
        db.refresh(scan)
        if scan.deleted_at is not None:
            db.rollback()
            return deltas
        placed = matrix(scan.pose) @ pose
        xyz = apply(placed, surface(grid, (k[0], k[1], k[2], k[3])))
        element = s.ElementCreate(
            id=key,
            class_name="keyframe",
            layer="photo",
            pose=pose_of(placed),
            bounds=[*xyz.min(0), *xyz.max(0)],
            provenance="observed",
            evidence_refs=[str(scan.sensor_id), str(scan.id)],
        )
        value = s.RevisionCreate(
            op="upsert",
            element=element,
            expected_version=0,
            preview_base64=base64.b64encode(data).decode(),
        )
        try:
            row = s.RevisionRead.model_validate(append(db, head, value, utcnow()))
        except ConflictError:
            # The other half of the pair got here first.
            db.rollback()
            continue
        db.commit()
        body = element.model_dump(mode="json", by_alias=True)
        created = row.created_at.isoformat()
        deltas.append(
            {
                "op": "upsert",
                "version": row.version,
                "ms": int(row.created_at.timestamp() * 1000),
                "element": {
                    **body,
                    "version": row.version,
                    "createdAt": created,
                    "supersededAt": None,
                },
            }
        )
    return deltas


#: Each decodes a 4K photo on a small machine that also answers the app.
_SLOTS = threading.Semaphore(2)


def publish(
    factory: sessionmaker[Session],
    storage: ObjectStorage,
    settings: Settings,
    bundle_id: uuid.UUID,
    segment_id: uuid.UUID,
) -> None:
    """After a segment completed and the phone has its answer: a background task."""
    with _SLOTS, factory() as db:
        try:
            deltas = ingest(db, storage, segment_id)
            scan = db.get(SceneScan, bundle_id) if deltas else None
            place = scan.scene_id if scan else None
        except Exception:
            db.rollback()
            logger.exception("Live photo failed for segment %s", segment_id)
            return
    if deltas and place:
        announce(settings, place, deltas)
    try:
        with factory() as db:
            queued = live_build.consider(db, settings, bundle_id, segment_id)
    except Exception:
        logger.exception("Live build not considered for %s", bundle_id)
        return
    if queued is not None:
        worker_wake.after_enqueue(settings)


def announce(settings: Settings, place: uuid.UUID, deltas: list[dict[str, Any]]) -> None:
    """Tell open viewers. One that misses it catches up at the next revision's gap."""
    if not (settings.livekit_url and settings.livekit_api_key and settings.livekit_api_secret):
        return

    async def send() -> None:
        async with (
            asyncio.timeout(6),
            api.LiveKitAPI(
                settings.livekit_url, settings.livekit_api_key, settings.livekit_api_secret
            ) as client,
        ):
            for delta in deltas:
                await client.room.send_data(
                    api.SendDataRequest(
                        room=f"scene-{place}",
                        data=json.dumps(delta).encode(),
                        kind=DataPacket.Kind.RELIABLE,
                        topic="state",
                    )
                )

    try:
        asyncio.run(send())
    except (TimeoutError, aiohttp.ClientError, api.TwirpError) as error:
        logger.warning("Live photo stored but not announced (%s)", type(error).__name__)
