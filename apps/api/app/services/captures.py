"""Captures and their uploads.

Bytes never pass through this service. It creates the multipart upload, hands out
presigned part URLs a window at a time, and records what the client reports back; the
object itself goes browser -> object storage.
"""

from __future__ import annotations

import logging
import math
import re
import time
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

import segno
from pydantic import ValidationError
from sqlalchemy import select, true, update
from sqlalchemy.orm import Session, selectinload, undefer

from app.config import Settings
from app.models import Artifact, Capture, CaptureDevice, CaptureFile, Job, JobStep, Site
from app.models.account import FOUNDER_ACCOUNT_ID, GUEST_ACCOUNT_ID
from app.models.enums import ArtifactKind, CaptureStatus, RunStatus, UploadStatus
from app.models.scene import SceneScan
from app.schemas.capture import (
    CaptureCreate,
    CaptureDetail,
    CaptureFileComplete,
    CaptureFileCreate,
    CaptureFilePartsRequest,
    CaptureFileRead,
    CaptureFileUpload,
    CaptureHandoff,
    CaptureQuality,
    CaptureRead,
    PresignedPart,
    UploadWindow,
)
from app.schemas.common import Attribution, LicenseMetadata, Provenance, TemporalExtent
from app.schemas.job import JobRead
from app.services import handoff, usage
from app.services.errors import ConflictError, GoneError, InvalidInputError, NotFoundError
from app.services.slugs import slugify
from app.storage import DEFAULT_EXPIRES_IN, MultipartPart, ObjectStorage
from app.storage.base import finish_upload, invalid_multipart

logger = logging.getLogger(__name__)
# Production keeps INFO only for the twin.* loggers (app/observability.py APP_LOGGERS).
upload_log = logging.getLogger("twin.uploads")

_MIB = 1024 * 1024

# New phones halve PUT count while limiting each retransmission to 16 MiB.
LEGACY_PART_SIZE_BYTES = 8 * _MIB
PART_SIZE_BYTES = 16 * _MIB
#: The smallest part object storage takes, for a bundle that could not finish a large one.
SMALL_PART_SIZE_BYTES = 5 * _MIB

# URLs are cheap to sign ahead. Staging files on the phone has its own smaller cap.
PRESIGN_WINDOW_PARTS = 32

MAX_MULTIPART_PARTS = 10_000

_UNSAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")
_DEFAULT_CONTENT_TYPE = "application/octet-stream"


def choose_part_size(total_bytes: int | None, minimum: int = PART_SIZE_BYTES) -> int:
    """Grow past the requested floor in whole MiB to stay under the provider limit."""
    required = math.ceil((total_bytes or 0) / MAX_MULTIPART_PARTS / _MIB) * _MIB
    return max(minimum, required)


def count_parts(total_bytes: int | None, part_size: int) -> int | None:
    """Parts for a declared size, or None when the client did not declare one."""
    if total_bytes is None:
        return None
    return max(1, math.ceil(total_bytes / part_size))


def object_name(filename: str) -> str:
    """The last path segment of `filename`, reduced to characters safe in a key."""
    stem = filename.replace("\\", "/").rsplit("/", maxsplit=1)[-1]
    safe = _UNSAFE_NAME.sub("-", stem).strip(".-")
    return safe[:200] or "file.bin"


def storage_key_for(capture_id: uuid.UUID, file_id: uuid.UUID, filename: str) -> str:
    """Keys are per-file, not per-name: two files called IMG_0001.MOV do not collide."""
    return f"captures/{capture_id}/source/{file_id}/{object_name(filename)}"


# --- captures ---------------------------------------------------------------


def _unique_slug(db: Session, base: str) -> str:
    slug = base
    counter = 2
    while db.scalar(select(Capture.id).where(Capture.slug == slug)) is not None:
        slug = f"{base}-{counter}"
        counter += 1
    return slug


def create_capture(
    db: Session,
    payload: CaptureCreate,
    *,
    scan_id: uuid.UUID | None = None,
    device: str | None = None,
    owner: uuid.UUID = FOUNDER_ACCOUNT_ID,
    recording_version: str | None = None,
) -> Capture:
    """A new capture, awaiting its files.

    `siteId` names the site the capture is a new epoch of. It is kept in
    `metadata.siteId` until a run registers the capture: `captures.site_id` stays "the site
    a run registered it into", which the upload page and the console read as "ready".
    """
    if payload.slug and db.scalar(select(Capture.id).where(Capture.slug == payload.slug)):
        raise ConflictError(f"capture slug '{payload.slug}' already exists")
    metadata = dict(payload.metadata)
    if payload.site_id is not None:
        site = db.get(Site, payload.site_id)
        if site is None or site.owner_id != owner:
            raise NotFoundError("site", payload.site_id)
        metadata["siteId"] = str(payload.site_id)
    capture = Capture(
        owner_id=owner,
        slug=payload.slug or _unique_slug(db, slugify(payload.name)),
        name=payload.name,
        description=payload.description,
        kind=payload.kind,
        status=CaptureStatus.AWAITING_FILES,
        device=payload.device,
        sensor=payload.sensor,
        captured_at=payload.captured_at,
        temporal_extent=payload.temporal_extent.model_dump(mode="json", by_alias=True)
        if payload.temporal_extent
        else None,
        metadata_=metadata,
        attribution=[a.model_dump(mode="json", by_alias=True) for a in payload.attribution],
        license=payload.license.model_dump(mode="json", by_alias=True) if payload.license else None,
        provenance=payload.provenance.model_dump(mode="json", by_alias=True)
        if payload.provenance
        else None,
    )
    db.add(capture)
    if recording_version:
        from app.models.privacy import Consent
        from app.services.consents import RECORDING

        db.flush()
        db.add(
            Consent(
                guest_capture_id=capture.id,
                document=RECORDING,
                version=recording_version,
                # Only the installation present at registration may move a bundle.
                surface="phone-unbound" if scan_id and not device else "phone",
            )
        )
    if scan_id is not None:
        # Link the preview and archive in the same transaction, including lost-response retries.
        db.flush()
        db.execute(
            update(SceneScan)
            .where(SceneScan.id == scan_id, SceneScan.capture_id.is_(None))
            .values(capture_id=capture.id)
        )
    if device:
        # The installation binding commits with the row, so no window exists in
        # which another phone could claim a just-created bundle.
        db.flush()
        db.add(CaptureDevice(capture_id=capture.id, device_hash=device))
    db.commit()
    refresh_capture(db, capture)
    return capture


def refresh_capture(db: Session, capture: Capture) -> None:
    """Read expiry with the locked or newly created row, keeping historical inserts deferred."""
    db.expire(capture)
    db.refresh(
        capture,
        attribute_names=[
            field.key
            for field in Capture.__mapper__.column_attrs
            if not field.deferred or field.key == "recording_expired_at"
        ],
    )


def list_captures(
    db: Session, *, limit: int = 50, offset: int = 0, owners: Sequence[uuid.UUID]
) -> list[Capture]:
    """Newest first: a capture panel is about what was just uploaded."""
    stmt = (
        select(Capture)
        .options(selectinload(Capture.files), undefer(Capture.recording_expired_at))
        .where(Capture.owner_id.in_(owners), ~Capture.metadata_.has_key("liveScan"))
        .order_by(Capture.created_at.desc(), Capture.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(db.scalars(stmt).all())


def get_capture(db: Session, capture_id: uuid.UUID) -> Capture:
    capture = db.get(Capture, capture_id, options=[undefer(Capture.recording_expired_at)])
    if capture is None:
        raise NotFoundError("capture", capture_id)
    return capture


# --- phone handoff ----------------------------------------------------------

#: QR error correction. "M" recovers ~15% of the symbol, which is what makes a code
#: readable off a glossy monitor at an angle; "L" is smaller but marginal in exactly
#: those conditions, and "Q"/"H" grow the symbol for a link that is on screen for seconds.
_QR_ERROR = "m"
#: 4 px per module, so the whole symbol is 212 px square for a token-length URL -- big
#: enough for a phone camera at arm's length. segno's SVG carries no viewBox, so this is
#: the rendered size, not a hint.
_QR_SCALE = 4
#: Quiet zone, in modules. The spec asks for 4; 2 is the practical minimum and survives a
#: light card on a dark panel, which is what this sits on.
_QR_BORDER = 2
#: Black on white, not `currentColor`: segno rejects it, and a scanner wants the real
#: thing. The white quiet zone is what makes the code readable on the console's dark glass.
_QR_DARK = "#000000"
_QR_LIGHT = "#ffffff"


def create_handoff(db: Session, settings: Settings, capture_id: uuid.UUID) -> CaptureHandoff:
    """Mint an upload link for one existing capture, and draw it.

    The capture is looked up first, so a handoff for a capture that does not exist is a
    404 rather than a token for nothing. This is the only place a handoff token is
    created, and reaching it needs the write token (see the router).
    """
    capture = get_capture(db, capture_id)
    now = int(time.time())
    key = handoff.key_for(settings)
    token = handoff.issue(key, capture.id, now=now)
    url = f"{settings.public_web_base.rstrip('/')}/upload.html#{token}"
    return CaptureHandoff(
        capture_id=capture.id,
        url=url,
        token=token,
        expires_at=datetime.fromtimestamp(now + handoff.TOKEN_TTL_SECONDS, tz=UTC),
        expires_in=handoff.TOKEN_TTL_SECONDS,
        renewable_until=datetime.fromtimestamp(now + handoff.RENEWABLE_FOR_SECONDS, tz=UTC),
        qr_svg=segno.make(url, error=_QR_ERROR).svg_inline(
            scale=_QR_SCALE,
            border=_QR_BORDER,
            dark=_QR_DARK,
            light=_QR_LIGHT,
            svgclass="qr-code",
            title="Scan to upload from a phone",
        ),
    )


# --- files ------------------------------------------------------------------


def get_file(db: Session, capture_id: uuid.UUID, file_id: uuid.UUID) -> CaptureFile:
    # Match bundle registration lock order before any provider-side effects.
    db.execute(select(Capture.id).where(Capture.id == capture_id).with_for_update())
    file = db.get(CaptureFile, file_id, with_for_update=True)
    if file is None or file.capture_id != capture_id:
        raise NotFoundError("capture file", file_id)
    return file


def _presign_window(
    storage: ObjectStorage, file: CaptureFile, *, first_part_number: int, count: int | None
) -> UploadWindow:
    if file.upload_id is None:  # pragma: no cover - guarded by the callers
        raise ConflictError(f"capture file {file.id} has no upload in progress")
    part_size = file.part_size or choose_part_size(file.bytes, LEGACY_PART_SIZE_BYTES)
    total = file.parts_total
    if total is not None and first_part_number > total:
        raise InvalidInputError(
            f"firstPartNumber {first_part_number} is past the last part ({total})"
        )
    window = min(count or PRESIGN_WINDOW_PARTS, PRESIGN_WINDOW_PARTS)
    last = first_part_number + window - 1
    if total is not None:
        last = min(last, total)
    parts = [
        PresignedPart(
            part_number=number,
            url=storage.presign_part(
                file.storage_key, file.upload_id, number, expires_in=DEFAULT_EXPIRES_IN
            ),
        )
        for number in range(first_part_number, last + 1)
    ]
    return UploadWindow(
        upload_id=file.upload_id,
        storage_key=file.storage_key,
        part_size=part_size,
        parts_total=total,
        parts=parts,
        expires_in=DEFAULT_EXPIRES_IN,
        next_part_number=None if total is not None and last >= total else last + 1,
    )


def register_file(
    db: Session, storage: ObjectStorage, capture_id: uuid.UUID, payload: CaptureFileCreate
) -> CaptureFileUpload:
    """Create the row and the multipart upload, and presign the first window."""
    capture = get_capture(db, capture_id)
    if capture.status not in {CaptureStatus.AWAITING_FILES, CaptureStatus.NOT_STARTED}:
        raise ConflictError(
            f"capture {capture.id} is {capture.status.value}; files can only be added "
            "before processing starts"
        )
    usage.admit_storage(db, capture.owner_id, payload.bytes)
    file_id = uuid.uuid4()
    key = storage_key_for(capture.id, file_id, payload.filename)
    content_type = payload.content_type or _DEFAULT_CONTENT_TYPE
    part_size = choose_part_size(payload.bytes, payload.part_size or PART_SIZE_BYTES)
    upload_id = storage.create_multipart(key, content_type)
    file = CaptureFile(
        id=file_id,
        capture_id=capture.id,
        filename=payload.filename,
        content_type=content_type,
        bytes=payload.bytes,
        storage_key=key,
        status=UploadStatus.IN_PROGRESS,
        upload_id=upload_id,
        part_size=part_size,
        parts_total=count_parts(payload.bytes, part_size),
        parts_completed=0,
    )
    db.add(file)
    db.commit()
    db.refresh(file)
    return CaptureFileUpload(
        file=file_to_read(file),
        upload=_presign_window(storage, file, first_part_number=1, count=None),
    )


#: An upload with no register, presign or completion for this long is abandoned. The
#: provider's own multipart lifetime (R2's lifecycle rule) can end sooner; past it every
#: part PUT fails, so retrying forever only blocks the phone's queue behind it.
STALE_UPLOAD = timedelta(hours=24)


def drop_upload(storage: ObjectStorage, file: CaptureFile) -> None:
    """Abort the provider's multipart if it still exists, and forget its handle."""
    if file.upload_id is not None:
        try:
            storage.abort_multipart(file.storage_key, file.upload_id)
        except Exception as exc:  # an expired upload is already gone at the provider
            logger.warning("Abort of %s failed (%s)", file.id, type(exc).__name__)
    file.upload_id = None
    file.parts_completed = 0


def expire_if_stale(
    storage: ObjectStorage, file: CaptureFile, now: datetime | None = None, *, plain: bool = False
) -> bool:
    now = now or datetime.now(tz=UTC)
    if file.status is not UploadStatus.IN_PROGRESS or now - file.updated_at < STALE_UPLOAD:
        return False
    if not plain and not file.capture.metadata_.get("bundleFormat"):
        return False
    drop_upload(storage, file)
    file.status = UploadStatus.ABORTED
    _refresh_capture_status(file.capture)
    return True


def expire_stale_uploads(
    db: Session, storage: ObjectStorage, now: datetime | None = None, *, limit: int = 50
) -> int:
    """Abandon silent uploads, oldest first. Bounded, so any request may call it."""
    now = now or datetime.now(tz=UTC)
    metered = usage.billing_settings(db) is not None
    stale = db.scalars(
        select(CaptureFile)
        .join(Capture)
        .where(
            true() if metered else Capture.metadata_["bundleFormat"].as_string().is_not(None),
            CaptureFile.status == UploadStatus.IN_PROGRESS,
            CaptureFile.updated_at < now - STALE_UPLOAD,
        )
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
        .order_by(CaptureFile.updated_at)
        .limit(limit)
    ).all()
    # Keep every lock until all selected handles have been checked.
    count = sum(expire_if_stale(storage, file, now, plain=metered) for file in stale)
    if stale:
        db.commit()
    if metered:
        from app.services import request_videos

        count += request_videos.expire_stale(db, storage, now, limit)
    return count


def expired(file: CaptureFile) -> GoneError:
    return GoneError(
        f"capture file {file.id} upload expired; register the bundle upload again to restart",
        code="upload_expired",
    )


def presign_parts(
    db: Session,
    storage: ObjectStorage,
    capture_id: uuid.UUID,
    file_id: uuid.UUID,
    payload: CaptureFilePartsRequest,
) -> UploadWindow:
    """The next window, or the same one again — this is also how a resume works."""
    file = get_file(db, capture_id, file_id)
    if expire_if_stale(storage, file):
        db.commit()
        raise expired(file)
    if file.status is UploadStatus.ABORTED:
        # Terminal for this upload id. The phone stops retrying and registers again.
        raise expired(file)
    if file.status is not UploadStatus.IN_PROGRESS or file.upload_id is None:
        raise ConflictError(
            f"capture file {file.id} is {file.status.value}; only an upload in progress "
            "can be presigned"
        )
    if usage.billing_settings(db) is not None:
        usage.admit_storage(db, file.capture.owner_id, file.bytes, file_id=file.id)
    window = _presign_window(
        storage, file, first_part_number=payload.first_part_number, count=payload.count
    )
    # Legacy resume high-water mark only. No storage acknowledgement is implied.
    file.parts_completed = max(file.parts_completed, payload.first_part_number - 1)
    # Activity, even when a retry re-presigns the same window.
    file.updated_at = datetime.now(tz=UTC)
    db.commit()
    return window


def complete_file(
    db: Session,
    storage: ObjectStorage,
    capture_id: uuid.UUID,
    file_id: uuid.UUID,
    payload: CaptureFileComplete,
) -> CaptureFile:
    file = get_file(db, capture_id, file_id)
    if expire_if_stale(storage, file):
        db.commit()
        raise expired(file)
    if file.status is UploadStatus.ABORTED:
        raise expired(file)
    if file.status is not UploadStatus.IN_PROGRESS or file.upload_id is None:
        raise ConflictError(
            f"capture file {file.id} is {file.status.value}; only an upload in progress "
            "can be completed"
        )
    parts: Sequence[MultipartPart] = [
        MultipartPart(part_number=part.part_number, etag=part.etag) for part in payload.parts
    ]
    limited = file.capture.owner_id == GUEST_ACCOUNT_ID or usage.admit_storage(
        db, file.capture.owner_id, file.bytes, file_id=file.id
    )
    try:
        stored = finish_upload(
            storage,
            file.storage_key,
            file.upload_id,
            parts,
            retryable=usage.billing_settings(db) is not None,
        )
    except Exception as error:
        if usage.billing_settings(db) is None or not invalid_multipart(error):
            raise
        # Release immediately. A plain multipart can still be retried before the sweep.
        file.updated_at = datetime.now(UTC) - STALE_UPLOAD
        db.commit()
        raise InvalidInputError("Upload incomplete. Retry the upload.") from None
    if limited and stored.size > (file.bytes or 0):
        # Storage was counted from the promised size.
        storage.delete_object(file.storage_key)
        file.status, file.upload_id = UploadStatus.ABORTED, None
        _refresh_capture_status(file.capture)
        db.commit()
        raise InvalidInputError("The file is larger than it said it would be")
    file.status = UploadStatus.COMPLETE
    file.bytes = stored.size
    # S3's ETag unless the client computed something better: for a multipart object it
    # is a digest of the part digests with a `-N` suffix, not an MD5 of the content.
    file.checksum = payload.checksum or stored.etag
    file.parts_completed = len(payload.parts)
    file.parts_total = len(payload.parts)
    file.upload_id = None
    _refresh_capture_status(file.capture)
    db.commit()
    db.refresh(file)
    elapsed = (datetime.now(UTC) - file.created_at).total_seconds()
    upload_log.info(
        "Upload complete capture=%s bytes=%d seconds=%.2f MB/s=%.2f parts=%d",
        capture_id,
        stored.size,
        elapsed,
        stored.size / elapsed / 1_000_000 if elapsed > 0 else 0,
        len(parts),
    )
    return file


def abort_file(
    db: Session, storage: ObjectStorage, capture_id: uuid.UUID, file_id: uuid.UUID
) -> CaptureFile:
    file = get_file(db, capture_id, file_id)
    if file.status is UploadStatus.COMPLETE:
        raise ConflictError(f"capture file {file.id} is already complete")
    if file.upload_id is not None:
        storage.abort_multipart(file.storage_key, file.upload_id)
    file.status = UploadStatus.ABORTED
    # The id is dead once S3 has aborted it; keeping it would invite a retry that
    # cannot work.
    file.upload_id = None
    _refresh_capture_status(file.capture)
    db.commit()
    db.refresh(file)
    return file


def _refresh_capture_status(capture: Capture) -> None:
    """A capture is ready to process once every file it is still waiting on has landed.

    Only ever moves between `awaiting-files` and `not-started`: `in-progress`,
    `complete` and `error` belong to a pipeline run, and an upload must not overwrite
    them.
    """
    if capture.status not in {CaptureStatus.AWAITING_FILES, CaptureStatus.NOT_STARTED}:
        return
    pending = {UploadStatus.NOT_STARTED, UploadStatus.IN_PROGRESS}
    complete = any(file.status is UploadStatus.COMPLETE for file in capture.files)
    waiting = any(file.status in pending for file in capture.files)
    capture.status = (
        CaptureStatus.NOT_STARTED if complete and not waiting else CaptureStatus.AWAITING_FILES
    )


# --- read models ------------------------------------------------------------


def file_to_read(file: CaptureFile) -> CaptureFileRead:
    return CaptureFileRead.model_validate(file)


def capture_to_read(capture: Capture) -> CaptureRead:
    return CaptureRead(**_capture_fields(capture))


def capture_to_detail(capture: Capture, jobs: Sequence[JobRead]) -> CaptureDetail:
    return CaptureDetail(**_capture_fields(capture), jobs=list(jobs))


def _capture_fields(capture: Capture) -> dict[str, object]:
    # Spelled out rather than model_validate(capture): the ORM attribute is
    # `metadata_`, because `metadata` on a SQLAlchemy model is the MetaData object.
    return {
        "id": capture.id,
        "slug": capture.slug,
        "name": capture.name,
        "description": capture.description,
        "status": capture.status,
        "kind": capture.kind,
        "device": capture.device,
        "sensor": capture.sensor,
        "captured_at": capture.captured_at,
        "temporal_extent": TemporalExtent.model_validate(capture.temporal_extent)
        if capture.temporal_extent
        else None,
        "georef_method": capture.georef_method,
        "scale_source": capture.scale_source,
        "uncertainty_m": capture.uncertainty_m,
        "quality": quality_of(capture),
        "metadata": {
            **capture.metadata_,
            "recordingExpiredAt": capture.recording_expired_at.isoformat(),
        }
        if capture.recording_expired_at
        else capture.metadata_,
        "attribution": [Attribution.model_validate(a) for a in capture.attribution],
        "license": LicenseMetadata.model_validate(capture.license) if capture.license else None,
        "provenance": Provenance.model_validate(capture.provenance) if capture.provenance else None,
        "site_id": capture.site_id,
        "files": [file_to_read(file) for file in capture.files],
        "created_at": capture.created_at,
        "updated_at": capture.updated_at,
    }


def quality_of(capture: Capture) -> CaptureQuality | None:
    """The stored verdict, or None -- including when what is stored no longer parses.

    The worker writes this already validated, so a failure here is a schema that moved
    under old rows; a capture list that 500s over one of them would be the worse answer.
    """
    return quality_from(capture.quality)


def quality_from(raw: object) -> CaptureQuality | None:
    """A stored `CaptureQuality` dump (a capture's or an epoch's), or None when there is
    none or it no longer parses."""
    if not raw:
        return None
    try:
        return CaptureQuality.model_validate(raw)
    except ValidationError:
        return None


def latest_splat_key(db: Session, capture_id: uuid.UUID) -> str:
    """The storage key of `canonical.ply` from the capture's newest finished run.

    The last step that wrote one wins: in photo-reconstruct `place` rewrites the trained
    splat into east/north/up, and that placed one is the capture's splat.
    """
    get_capture(db, capture_id)
    key = db.scalar(
        select(Artifact.storage_key)
        .join(JobStep, Artifact.job_step_id == JobStep.id)
        .join(Job, JobStep.job_id == Job.id)
        .where(
            Job.capture_id == capture_id,
            Job.status == RunStatus.COMPLETE,
            Artifact.kind == ArtifactKind.SPLAT,
        )
        .order_by(Job.finished_at.desc(), JobStep.ordinal.desc())
        .limit(1)
    )
    if key is None:
        raise NotFoundError("finished splat for capture", capture_id)
    return key


def latest_model_key(db: Session, capture_id: uuid.UUID) -> str:
    get_capture(db, capture_id)
    key = db.scalar(
        select(Artifact.storage_key)
        .join(JobStep, Artifact.job_step_id == JobStep.id)
        .join(Job, JobStep.job_id == Job.id)
        .where(
            Job.capture_id == capture_id,
            Job.status == RunStatus.COMPLETE,
            Job.recipe == "model-reconstruct",
            Artifact.kind == ArtifactKind.MESH,
            Artifact.storage_key.endswith("/model.glb"),
        )
        .order_by(Job.finished_at.desc())
        .limit(1)
    )
    if key is None:
        raise NotFoundError("finished mesh for capture", capture_id)
    return key
