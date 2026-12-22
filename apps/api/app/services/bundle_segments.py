"""Finished archive members uploaded while the scan is still recording.

The phone cannot know at Stop what reached the server, so the post-scan upload diff
asks (`upload_diff.held`) and leaves out what a complete segment holds. The worker
puts those members back beside the archive before the pipeline reads the bundle
(`members_for`). A segment that never completes holds nothing, so the member travels
in the archive as before: nothing depends on the live upload succeeding.
"""

from __future__ import annotations

import hashlib
import logging
import tarfile
import uuid
from collections.abc import Sequence
from datetime import datetime

from botocore.exceptions import ClientError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import BundleSegment, Capture, CaptureDevice
from app.models.base import utcnow
from app.models.enums import UploadStatus
from app.schemas.capture import CaptureFileComplete, PresignedPart, UploadWindow
from app.schemas.scene import SegmentCreate, SegmentMember, SegmentRead, SegmentUpload
from app.services import captures, upload_diff
from app.services.errors import ConflictError, InvalidInputError, NotFoundError
from app.storage import DEFAULT_EXPIRES_IN, MultipartPart, ObjectStorage

CONTENT_TYPE = "application/x-hex-capture-segment"
#: One part each, so a segment is never larger than one multipart part.
MAX_BYTES = captures.PART_SIZE_BYTES
#: At most 32 GiB of live segments per bundle.
MAX_SEGMENTS = 4096
RESERVED = {".", "..", "manifest.json"}
#: The upload input's subfolder for segments, next to capture.hexcap.
LIVE_DIR = "live"


def ustar_size_of(sizes: Sequence[int]) -> int:
    """512-byte header plus padded bytes per member, then two zero blocks."""
    return sum(512 + -(-size // 512) * 512 for size in sizes) + 1024


def ustar_size(members: Sequence[SegmentMember]) -> int:
    return ustar_size_of([m.bytes for m in members])


def to_read(segment: BundleSegment) -> SegmentRead:
    return SegmentRead(
        id=segment.id,
        bundle_id=segment.bundle_id,
        bytes=segment.bytes,
        status=segment.status.value,
        members=[SegmentMember.model_validate(m) for m in segment.members],
    )


def _window(storage: ObjectStorage, segment: BundleSegment) -> UploadWindow:
    assert segment.upload_id is not None
    url = storage.presign_part(
        segment.storage_key,
        segment.upload_id,
        1,
        content_length=segment.bytes,
        expires_in=DEFAULT_EXPIRES_IN,
    )
    return UploadWindow(
        upload_id=segment.upload_id,
        storage_key=segment.storage_key,
        part_size=MAX_BYTES,
        parts_total=1,
        parts=[PresignedPart(part_number=1, url=url)],
        expires_in=DEFAULT_EXPIRES_IN,
        next_part_number=None,
    )


def expire_unused(db: Session, storage: ObjectStorage, now: datetime, limit: int = 8) -> int:
    """Sweep abandoned uploads and objects. A positive diff pins a segment:
    even a phone offline for weeks can resume its already shortened archive.
    """
    stale = db.scalars(
        select(BundleSegment)
        .where(~BundleSegment.promised, BundleSegment.updated_at < now - captures.STALE_UPLOAD)
        .order_by(BundleSegment.updated_at)
        .limit(limit)
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    ).all()
    removed = 0
    for segment in stale:
        try:
            if segment.upload_id:
                try:
                    storage.abort_multipart(segment.storage_key, segment.upload_id)
                except ClientError as exc:
                    if exc.response["Error"]["Code"] != "NoSuchUpload":
                        raise
            # Completion may have succeeded at storage just before a DB rollback.
            storage.delete_object(segment.storage_key)
        except Exception as exc:
            logging.getLogger(__name__).warning("Segment cleanup failed (%s)", type(exc).__name__)
            segment.updated_at = now
            continue
        db.delete(segment)
        removed += 1
    if stale:
        db.commit()
    return removed


def register(
    db: Session,
    storage: ObjectStorage,
    bundle_id: uuid.UUID,
    segment_id: uuid.UUID,
    payload: SegmentCreate,
    device: str | None,
    *,
    phone: bool,
) -> SegmentUpload:
    """Begin, or recover after a lost reply, one segment of a scan still recording."""
    expire_unused(db, storage, utcnow())
    if not upload_diff.owns_segments(db, bundle_id, device, phone=phone):
        raise NotFoundError("scan", bundle_id)
    names = [m.path for m in payload.members]
    if len(set(names)) != len(names) or RESERVED.intersection(names):
        raise InvalidInputError("segment members must be distinct archive members")
    if payload.bytes != ustar_size(payload.members) or payload.bytes > MAX_BYTES:
        raise InvalidInputError("segment bytes must be the USTAR size, at most one part")
    members = [m.model_dump() for m in payload.members]
    existing = db.get(BundleSegment, segment_id, with_for_update=True)
    if existing is not None:
        if (
            existing.bundle_id != bundle_id
            or existing.device_hash != device
            or existing.members != members
            or existing.bytes != payload.bytes
        ):
            raise ConflictError("segment identifier belongs to another upload")
        if existing.status is UploadStatus.COMPLETE:
            return SegmentUpload(segment=to_read(existing), upload=None)
        if existing.status is not UploadStatus.IN_PROGRESS or existing.upload_id is None:
            raise ConflictError(f"segment {segment_id} is {existing.status.value}")
        existing.updated_at = utcnow()
        db.commit()
        return SegmentUpload(segment=to_read(existing), upload=_window(storage, existing))
    count = db.scalar(
        select(func.count()).select_from(BundleSegment).where(BundleSegment.bundle_id == bundle_id)
    )
    if (count or 0) >= MAX_SEGMENTS:
        raise ConflictError("this scan has reached its live segment limit")
    key = f"captures/bundles/{bundle_id}/live/{segment_id}.hexseg"
    segment = BundleSegment(
        id=segment_id,
        bundle_id=bundle_id,
        device_hash=device,
        storage_key=key,
        bytes=payload.bytes,
        members=members,
        status=UploadStatus.IN_PROGRESS,
        upload_id=storage.create_multipart(key, CONTENT_TYPE),
    )
    db.add(segment)
    db.commit()
    return SegmentUpload(segment=to_read(segment), upload=_window(storage, segment))


def complete(
    db: Session, bundle_id: uuid.UUID, device: str | None, *, lock: bool = False
) -> list[BundleSegment]:
    """This installation's complete segments for a scan, oldest first."""
    query = (
        select(BundleSegment)
        .where(
            BundleSegment.bundle_id == bundle_id,
            BundleSegment.status == UploadStatus.COMPLETE,
            BundleSegment.device_hash.is_(None)
            if device is None
            else BundleSegment.device_hash == device,
        )
        .order_by(BundleSegment.created_at, BundleSegment.id)
    )
    return list(db.scalars(query.with_for_update() if lock else query))


def finish(
    db: Session,
    storage: ObjectStorage,
    bundle_id: uuid.UUID,
    segment_id: uuid.UUID,
    payload: CaptureFileComplete,
    device: str | None,
    *,
    phone: bool = True,
) -> SegmentRead:
    if not upload_diff.owns_segments(db, bundle_id, device, phone=phone):
        raise NotFoundError("scan", bundle_id)
    segment = db.get(BundleSegment, segment_id, with_for_update=True)
    if segment is None or segment.bundle_id != bundle_id or segment.device_hash != device:
        raise NotFoundError("segment", segment_id)
    if segment.status is UploadStatus.COMPLETE:
        return to_read(segment)
    if segment.status is not UploadStatus.IN_PROGRESS or segment.upload_id is None:
        raise ConflictError(f"segment {segment_id} is {segment.status.value}")
    if len(payload.parts) != 1 or payload.parts[0].part_number != 1:
        raise InvalidInputError("a live segment requires exactly part one")
    parts = [MultipartPart(part_number=p.part_number, etag=p.etag) for p in payload.parts]
    stored = storage.complete_multipart(segment.storage_key, segment.upload_id, parts)
    segment.upload_id = None
    if stored.size != segment.bytes:
        # Never vouch for members the object does not hold at their declared size.
        segment.status = UploadStatus.ERROR
        db.commit()
        storage.delete_object(segment.storage_key)
        raise InvalidInputError("segment size differs from its member list")
    segment.status = UploadStatus.COMPLETE
    db.commit()
    return to_read(segment)


def verified(storage: ObjectStorage, segment: BundleSegment) -> set[tuple[str, int, str]]:
    """Check the actual bounded object at diff time. Parse fixed headers only,
    never follow links or consume extension records from the phone.
    """
    if not (0 < segment.bytes <= MAX_BYTES):
        return set()
    try:
        data = storage.get_object_range(segment.storage_key, 0, segment.bytes + 1)
    except Exception:
        # Missing or unavailable storage must result in a full upload.
        return set()
    if len(data) != segment.bytes:
        return set()
    result = set()
    offset = 0
    for item in segment.members:
        header = data[offset : offset + 512]
        if header[257:265] != b"ustar\x0000" or header[156:157] != tarfile.REGTYPE:
            return set()
        try:
            member = tarfile.TarInfo.frombuf(header, "ascii", "strict")
        except (ValueError, tarfile.TarError):
            return set()
        if member.name != item["path"] or member.size != item["bytes"] or member.name in RESERVED:
            return set()
        offset += 512
        end = offset + member.size
        result.add((member.name, member.size, hashlib.sha256(data[offset:end]).hexdigest()))
        offset = (end + 511) // 512 * 512
    if data[offset:] != bytes(1024):
        return set()
    return result


def members_for(db: Session, capture: Capture) -> list[tuple[uuid.UUID, str]]:
    """The live segments the worker places beside a bundle capture's archive.

    Only the installation that began the bundle: the same scope as the diff that told
    that phone it could leave these members out.
    """
    slug = capture.slug or ""
    if not slug.startswith("hex-"):
        return []
    try:
        bundle_id = uuid.UUID(slug[4:])
    except ValueError:
        return []
    bound = db.get(CaptureDevice, capture.id)
    return [
        (segment.id, segment.storage_key)
        for segment in complete(db, bundle_id, bound.device_hash if bound else None)
        if segment.promised
    ]
