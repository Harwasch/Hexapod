"""Finished archive members uploaded while the scan is still recording.

The phone cannot know at Stop what reached the server, so the post-scan upload diff
asks (`upload_diff.held`) and leaves out what a complete segment holds. The worker
puts those members back beside the archive before the pipeline reads the bundle
(`members_for`). A segment that never completes holds nothing, so the member travels
in the archive as before: nothing depends on the live upload succeeding.

If storage later loses or damages a promised segment, normalize raises
`ArchiveIncompleteError`. The worker then marks the bundle (`require_full_archive`):
its promises are dropped, the diff never vouches again, and the phone's next
archive registration or process call is a 409 `archive_incomplete`. The phone
discards its upload state and sends a full archive under the same bundle id.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import tarfile
import uuid
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta

from botocore.exceptions import ClientError
from fastapi import BackgroundTasks
from sqlalchemy import String, and_, cast, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.models import BundleSegment, Capture, CaptureDevice
from app.models.base import utcnow
from app.models.enums import CaptureStatus, UploadStatus
from app.models.scene import Scene, SceneScan
from app.schemas.capture import CaptureFileComplete, PresignedPart, UploadWindow
from app.schemas.scene import SegmentCreate, SegmentMember, SegmentRead, SegmentUpload
from app.services import captures, upload_diff, usage
from app.services.errors import ConflictError, InvalidInputError, NotFoundError
from app.storage import DEFAULT_EXPIRES_IN, MultipartPart, ObjectStorage
from app.storage.base import ObjectBody, finish_upload

CONTENT_TYPE = "application/x-hex-capture-segment"
#: One part each, so a segment is never larger than one multipart part.
MAX_BYTES = captures.LEGACY_PART_SIZE_BYTES
#: At most 32 GiB of live segments per bundle.
MAX_SEGMENTS = 4096
RESERVED = {".", "..", "manifest.json"}
#: The upload input's subfolder for segments, next to capture.hexcap.
LIVE_DIR = "live"
#: `capture_bundle.ArchiveIncompleteError` by the name it crosses the worker's line
#: protocol with, and the Problem code the phone branches on.
ARCHIVE_INCOMPLETE_ERROR = "ArchiveIncompleteError"
ARCHIVE_INCOMPLETE = "archive_incomplete"
#: Capture metadata, set once and never cleared: this bundle takes full archives only.
#: `rejectedBytes` is the size of the shortened archive that cannot be completed.
FULL_ARCHIVE = "fullArchive"
#: How long finished segments outlive a scan whose archive never came. The phone may have
#: failed to save it, and then these are the only copy until an app update repairs it.
KEEP_WITHOUT_CAPTURE = timedelta(days=14)


def photos_enabled() -> bool:
    return os.getenv("HEX_PHONE_PHOTOS") == "1"


def usable_photos(count: int) -> bool:
    if not count or not photos_enabled():
        return False
    # API-only hosts need no pipeline installation for ordinary archive diffs.
    from app.worker.pipeline_bridge import usable_photo_count

    return usable_photo_count(count)


def _photo_names(names: list[str]) -> bool:
    return (
        len(names) == 2
        and re.fullmatch(r"photo_[0-9]{8}\.jpg", names[0]) is not None
        and names[1] == names[0][:-4] + ".json"
    )


def is_photo(segment: BundleSegment) -> bool:
    return _photo_names([m["path"] for m in segment.members])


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
        members=[SegmentMember(path=m["path"], bytes=m["bytes"]) for m in segment.members],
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
    even a phone offline for weeks can resume its already shortened archive. Finished
    segments of a scan still without a capture stay for `KEEP_WITHOUT_CAPTURE`.
    """
    awaited = and_(
        BundleSegment.status == UploadStatus.COMPLETE,
        BundleSegment.updated_at >= now - KEEP_WITHOUT_CAPTURE,
        select(SceneScan.id)
        .join(Scene, Scene.id == SceneScan.scene_id)
        .where(
            SceneScan.id == BundleSegment.bundle_id,
            SceneScan.capture_id.is_(None),
            SceneScan.deleted_at.is_(None),
            Scene.deleted_at.is_(None),
        )
        .exists(),
        ~select(Capture.id)
        .where(Capture.slug == func.concat("hex-", cast(BundleSegment.bundle_id, String)))
        .exists(),
    )
    stale = db.scalars(
        select(BundleSegment)
        .where(
            ~BundleSegment.promised,
            BundleSegment.updated_at < now - captures.STALE_UPLOAD,
            ~awaited,
        )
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
    for member in payload.members:
        if member.path.startswith("rgb.mov.part_") and (
            not re.fullmatch(r"rgb\.mov\.part_[0-9]{8}", member.path) or member.bytes != 4 << 20
        ):
            raise InvalidInputError("live movie pieces must be full 4 MiB ranges")
    if any(name.startswith("photo_") for name in names) and (
        not photos_enabled() or not _photo_names(names)
    ):
        raise InvalidInputError("phone photos disabled or invalid photo pair")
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
            or to_read(existing).members != payload.members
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
    if usage.billing_settings(db) is not None:
        owner = db.scalar(
            select(Scene.owner_id)
            .join(SceneScan, SceneScan.scene_id == Scene.id)
            .where(SceneScan.id == bundle_id)
        )
        if owner is None:
            raise NotFoundError("scan", bundle_id)
        usage.admit_storage(db, owner, payload.bytes)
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
    background: BackgroundTasks,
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
    stored = finish_upload(
        storage,
        segment.storage_key,
        segment.upload_id,
        parts,
        retryable=usage.billing_settings(db) is not None,
    )
    segment.upload_id = None
    if stored.size != segment.bytes:
        # Never vouch for members the object does not hold at their declared size.
        segment.status = UploadStatus.ERROR
        db.commit()
        storage.delete_object(segment.storage_key)
        raise InvalidInputError("segment size differs from its member list")
    segment.status = UploadStatus.COMPLETE
    db.commit()
    if not is_photo(segment):
        factory = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
        background.add_task(cache_hashes, factory, storage, segment_id)
    return to_read(segment)


# Share the limit across all requests and event loops. Queued hashes wait without
# occupying the request thread pool. A Stop diff can still verify immediately.
_HASH_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="segment-hash")
_HASH_CHUNK = 256 * 1024


async def cache_hashes(
    factory: sessionmaker[Session], storage: ObjectStorage, segment_id: uuid.UUID
) -> None:
    try:
        await asyncio.get_running_loop().run_in_executor(
            _HASH_POOL, _cache_hashes, factory, storage, segment_id
        )
    except Exception as exc:
        # This is a cache. Never prevent the next background task (live photos).
        logging.getLogger(__name__).warning("Segment hash failed (%s)", type(exc).__name__)


def _cache_hashes(
    factory: sessionmaker[Session], storage: ObjectStorage, segment_id: uuid.UUID
) -> None:
    # Release the connection before storage I/O. Only lock for the cache write,
    # preserving any promise made by a concurrent diff.
    with factory() as db:
        segment = db.get(BundleSegment, segment_id)
        if segment is None or segment.status is not UploadStatus.COMPLETE:
            return
    checked = verified(storage, segment)
    if not checked:
        return
    hashes = {name: digest for name, _, digest in checked}
    with factory() as db:
        current = db.get(BundleSegment, segment_id, with_for_update=True)
        if (
            current is None
            or current.status is not UploadStatus.COMPLETE
            or current.created_at != segment.created_at
            or current.members != segment.members
        ):
            return
        current.members = [{**m, "sha256": hashes[m["path"]]} for m in segment.members]
        db.commit()


def _read_exact(body: ObjectBody, size: int) -> bytes:
    data = bytearray()
    while len(data) < size:
        chunk = body.read(size - len(data))
        if not chunk:
            raise EOFError
        data.extend(chunk)
    return bytes(data)


def verified(storage: ObjectStorage, segment: BundleSegment) -> set[tuple[str, int, str]]:
    """Hash only bounded USTAR members with the registered names, sizes and order."""
    if not (0 < segment.bytes <= MAX_BYTES):
        return set()
    if ustar_size_of([m["bytes"] for m in segment.members]) != segment.bytes:
        return set()
    result = set()
    try:
        with closing(storage.open_object(segment.storage_key)) as body:
            for item in segment.members:
                header = _read_exact(body, 512)
                if header[257:265] != b"ustar\x0000" or header[156:157] != tarfile.REGTYPE:
                    return set()
                member = tarfile.TarInfo.frombuf(header, "ascii", "strict")
                if (
                    member.name != item["path"]
                    or member.size != item["bytes"]
                    or member.name in RESERVED
                ):
                    return set()
                digest = hashlib.sha256()
                remaining = member.size
                while remaining:
                    chunk = body.read(min(remaining, _HASH_CHUNK))
                    if not chunk:
                        return set()
                    digest.update(chunk)
                    remaining -= len(chunk)
                _read_exact(body, -member.size % 512)
                result.add((member.name, member.size, digest.hexdigest()))
            if _read_exact(body, 1024) != bytes(1024) or body.read(1):
                return set()
    except Exception:
        # Missing, malformed or unavailable storage leaves the bytes in the archive.
        return set()
    return result


def bundle_of(capture: Capture) -> uuid.UUID | None:
    slug = capture.slug or ""
    if not slug.startswith("hex-"):
        return None
    try:
        return uuid.UUID(slug[4:])
    except ValueError:
        return None


def members_for(
    db: Session, capture: Capture, *, photos: bool = False
) -> list[tuple[uuid.UUID, str]]:
    """The live segments the worker places beside a bundle capture's archive.

    Only the installation that began the bundle: the same scope as the diff that told
    that phone it could leave these members out.
    """
    bundle_id = bundle_of(capture)
    if bundle_id is None or (photos and not photos_enabled()):
        return []
    bound = db.get(CaptureDevice, capture.id)
    # Complete photos remain usable even if a diff timed out. A pinned
    # photo never becomes a required archive member.
    selected = [
        (segment.id, segment.storage_key)
        for segment in complete(db, bundle_id, bound.device_hash if bound else None)
        if (photos or segment.promised) and is_photo(segment) == photos
    ]
    if photos and not usable_photos(len(selected)):
        return []
    return selected


def archive_incomplete(error_type: str, error: str) -> bool:
    """Whether a stage failed because the archive's promised members are gone."""
    if error_type == ARCHIVE_INCOMPLETE_ERROR:
        return True
    return error_type == "RemoteStageError" and f": {ARCHIVE_INCOMPLETE_ERROR}:" in error


def full_archive_required(capture: Capture) -> bool:
    return FULL_ARCHIVE in (capture.metadata_ or {})


def refuse_incomplete(capture: Capture, registering: int | None = None) -> None:
    """409 `archive_incomplete` while the offered or current archive is the short one.

    `registering`: the size the phone offers to upload. Otherwise a process call,
    refused while no archive other than the short one has been registered.
    """
    marker = (capture.metadata_ or {}).get(FULL_ARCHIVE)
    if not isinstance(marker, dict):
        return
    short = marker.get("rejectedBytes")
    current = capture.files[0].bytes if len(capture.files) == 1 else None
    if (registering if registering is not None else current) not in (short, None):
        return
    raise ConflictError(
        "storage lost members this archive left out; upload the full archive again",
        code=ARCHIVE_INCOMPLETE,
    )


def require_full_archive(db: Session, capture_id: uuid.UUID) -> None:
    """Storage lost bytes a diff promised. Only the phone still has them.

    Idempotent. Drops every promise for the bundle (the sweep reclaims the objects),
    stops the diff from vouching again, and sets the short archive aside so that only
    a different, full archive can be registered next. The caller commits this
    together with the failed job.
    """
    capture = db.get(Capture, capture_id, with_for_update=True, populate_existing=True)
    bundle_id = bundle_of(capture) if capture is not None else None
    if capture is None or bundle_id is None:
        return
    # Serialize with held() before clearing promises, including any it just made.
    db.get(SceneScan, bundle_id, with_for_update=True)
    file = capture.files[0] if len(capture.files) == 1 else None
    if file is not None and file.status is UploadStatus.COMPLETE:
        # Set the short archive aside: only another size can be registered next.
        capture.metadata_ = {
            **(capture.metadata_ or {}),
            FULL_ARCHIVE: {"rejectedBytes": file.bytes},
        }
        file.status = UploadStatus.ERROR
        capture.status = CaptureStatus.AWAITING_FILES
    elif not full_archive_required(capture):
        capture.metadata_ = {**(capture.metadata_ or {}), FULL_ARCHIVE: {"rejectedBytes": None}}
    for segment in db.scalars(
        select(BundleSegment)
        .where(BundleSegment.bundle_id == bundle_id, BundleSegment.promised)
        .with_for_update()
    ):
        segment.promised = False
        segment.updated_at = utcnow()
