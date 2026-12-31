"""Idempotent bundle entry points over the existing capture/multipart/job ledger."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import select, text, update
from sqlalchemy.orm import Session, undefer

from app.config import Settings
from app.models import Capture, CaptureFile, Job
from app.models.account import FOUNDER_ACCOUNT_ID
from app.models.enums import CaptureKind, CaptureStatus, UploadStatus
from app.models.scene import Scene, SceneScan
from app.schemas.capture import CaptureCreate, CaptureFileCreate, CaptureFileRead
from app.schemas.job import JobCreate
from app.services import bundle_segments, captures, jobs, phone_access, phone_history, usage
from app.services.errors import ConflictError, InvalidInputError, NotFoundError
from app.storage import ObjectStorage

logger = logging.getLogger(__name__)

FORMAT = "hex-capture-v1"
MODEL_FORMAT = "hex-capture-v2"
FORMATS = (FORMAT, MODEL_FORMAT)
CONTENT_TYPE = "application/x-hex-capture"
PARAMS = {"normalize": {"capture_bundle": True}, "pose": {"capture_bundle": True}}


def begin(
    db: Session,
    bundle_id: uuid.UUID,
    payload: CaptureCreate,
    *,
    phone_settings: Settings | None = None,
    device: str | None = None,
    owner: uuid.UUID = FOUNDER_ACCOUNT_ID,
) -> Capture:
    # The client persists this UUID BEFORE its first request. A lost response must not
    # create a second capture. Transaction lock also covers simultaneous first requests.
    key = int.from_bytes(bundle_id.bytes[:8], "big", signed=True)
    db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})
    version = payload.metadata.get("bundleVersion", 1)
    # iOS encodes numeric metadata as Doubles. JSON 2 and 2.0 denote the same
    # version, but booleans also compare equal to integers in Python.
    if type(version) not in (int, float) or version not in (1, 2):
        raise InvalidInputError("unsupported capture bundle version")
    requested = MODEL_FORMAT if version == 2 else FORMAT
    slug = f"hex-{bundle_id}"
    existing = db.scalar(
        select(Capture).options(undefer(Capture.recording_expired_at)).where(Capture.slug == slug)
    )
    if phone_settings is not None:
        if existing is not None:
            phone_access.controlled_capture(db, existing.id, device)
        scan = db.get(SceneScan, bundle_id, with_for_update=True, populate_existing=True)
        if scan is not None:
            place = db.get(Scene, scan.scene_id)
            if not place or not place.phone_owned:
                raise NotFoundError("scan", bundle_id)
            if scan.device_hash is not None and scan.device_hash != device:
                raise NotFoundError("scan", bundle_id)
            if device and scan.device_hash is None:
                scan.device_hash = device
    if existing is not None:
        if existing.metadata_.get("bundleFormat") != requested:
            raise ConflictError("bundle identifier belongs to another capture")
        bind(db, existing, device)
        return existing
    if payload.kind != CaptureKind.VIDEO:
        raise InvalidInputError("a capture bundle must have kind video")
    if phone_settings is not None:
        phone_access.creation_budget(db, phone_settings)
        if payload.site_id is not None:
            phone_access.check_join_site(db, payload.site_id)
        payload = payload.model_copy(
            update={"metadata": {**payload.metadata, "origin": phone_access.ORIGIN}}
        )
    value = payload.model_copy(
        update={"slug": slug, "metadata": {**payload.metadata, "bundleFormat": requested}}
    )
    return captures.create_capture(
        db,
        value,
        scan_id=bundle_id,
        device=device,
        owner=owner,
        recording_version=(
            phone_settings.recording_version if phone_settings and phone_settings.rights else None
        ),
    )


def bind(db: Session, capture: Capture, device: str | None) -> None:
    """Claim an unbound (legacy) bundle for the first installation to name it.

    Never rebinds. `begin` holds the bundle's advisory lock, and a racing
    claim from elsewhere loses on the primary key.
    """
    if device:
        if not phone_history.claim_capture(db, capture.id, device):
            raise NotFoundError("capture", capture.id)
        db.commit()


def locked_capture(db: Session, capture_id: uuid.UUID) -> Capture:
    capture = captures.get_capture(db, capture_id)
    db.execute(select(Capture.id).where(Capture.id == capture_id).with_for_update())
    captures.refresh_capture(db, capture)
    if capture.recording_expired_at:
        raise ConflictError("Recording expired.", code="recording_expired")
    if capture.kind != CaptureKind.VIDEO or capture.metadata_.get("bundleFormat") not in FORMATS:
        raise InvalidInputError("capture is not a supported bundle")
    return capture


def register(
    db: Session, storage: ObjectStorage, capture_id: uuid.UUID, payload: CaptureFileCreate
) -> CaptureFileRead:
    if (
        payload.filename != "capture.hexcap"
        or payload.content_type != CONTENT_TYPE
        or payload.bytes is None
        or payload.bytes <= 0
    ):
        raise InvalidInputError(
            "bundle requires capture.hexcap, its content type and positive bytes"
        )
    # Builds 57-60 omit partSize. A resume always uses the existing row's boundaries.
    if payload.part_size is None:
        payload = payload.model_copy(update={"part_size": captures.LEGACY_PART_SIZE_BYTES})
    # Any bundle registration also abandons other phones' silent uploads, so one
    # expired archive cannot hold a capture queue (or its storage) forever.
    captures.expire_stale_uploads(db, storage)
    # The sweep can commit. Acquire the registration lock only afterwards.
    capture = locked_capture(db, capture_id)
    bundle_segments.refuse_incomplete(capture, registering=payload.bytes)
    if capture.files:
        if len(capture.files) != 1:
            raise ConflictError("bundle requires exactly one archive")
        file = capture.files[0]
        db.refresh(file, with_for_update=True)
        if file.filename != payload.filename or file.content_type != CONTENT_TYPE:
            raise ConflictError("bundle upload differs from the existing upload")
        if file.status is UploadStatus.COMPLETE:
            if file.bytes != payload.bytes:
                raise ConflictError("bundle upload differs from the existing upload")
            return captures.file_to_read(file)
        if (
            file.status is UploadStatus.IN_PROGRESS
            and file.bytes == payload.bytes
            and not captures.expire_if_stale(storage, file)
        ):
            if nothing_arrived(storage, file):
                small = payload.model_copy(update={"part_size": captures.SMALL_PART_SIZE_BYTES})
                return restart(db, storage, capture, file, small)
            file.updated_at = datetime.now(tz=UTC)
            db.commit()
            return captures.file_to_read(file)  # resume
        # A manual retry after an expired, aborted or failed upload, or a rebuilt
        # archive of another size, restarts the same bundle on the same row.
        return restart(db, storage, capture, file, payload)
    return captures.register_file(db, storage, capture_id, payload).file


def nothing_arrived(storage: ObjectStorage, file: CaptureFile) -> bool:
    """A 16 MiB upload registered again before storage finished a single part.

    The phone registers again only once none of its PUTs are running, so every one of
    them failed. It stages and sends several parts side by side: on a slow link, or with
    little free space, small ones can finish where large ones never do. Builds that ask
    for 16 MiB follow a new upload id to its own part size; older rows are 8 MiB.
    """
    if file.upload_id is None or (file.part_size or 0) <= captures.LEGACY_PART_SIZE_BYTES:
        return False
    try:
        return not storage.has_parts(file.storage_key, file.upload_id)
    except Exception as exc:  # unknown is not empty: keep the upload as it is
        logger.warning("Listing parts of %s failed (%s)", file.id, type(exc).__name__)
        return False


def restart(
    db: Session,
    storage: ObjectStorage,
    capture: Capture,
    file: CaptureFile,
    payload: CaptureFileCreate,
) -> CaptureFileRead:
    if capture.status not in (CaptureStatus.AWAITING_FILES, CaptureStatus.NOT_STARTED):
        raise ConflictError(f"capture {capture.id} is {capture.status.value}")
    usage.admit_storage(
        db,
        capture.owner_id,
        payload.bytes,
        file_id=file.id,
    )
    captures.drop_upload(storage, file)
    assert payload.bytes is not None
    file.bytes = payload.bytes
    file.upload_id = storage.create_multipart(file.storage_key, CONTENT_TYPE)
    file.part_size = captures.choose_part_size(
        payload.bytes, payload.part_size or captures.LEGACY_PART_SIZE_BYTES
    )
    file.parts_total = captures.count_parts(payload.bytes, file.part_size)
    db.execute(
        update(SceneScan)
        .where(SceneScan.capture_id == capture.id)
        .values(
            upload_fraction=None,
            upload_confirmed_bytes=None,
            upload_bytes_per_second=None,
            upload_reported_at=None,
        )
    )
    file.parts_completed = 0
    file.checksum = None
    file.status = UploadStatus.IN_PROGRESS
    file.updated_at = datetime.now(tz=UTC)
    capture.status = CaptureStatus.AWAITING_FILES
    db.commit()
    db.refresh(file)
    return captures.file_to_read(file)


def completed_capture(db: Session, capture_id: uuid.UUID) -> Capture:
    """Lock and validate the single completed archive for processing or correction."""
    capture = locked_capture(db, capture_id)
    bundle_segments.refuse_incomplete(capture)
    if (
        len(capture.files) != 1
        or capture.files[0].status != UploadStatus.COMPLETE
        or capture.files[0].filename != "capture.hexcap"
        or capture.files[0].content_type != CONTENT_TYPE
    ):
        raise ConflictError("complete the single bundle archive before processing")
    return capture


def process(db: Session, capture_id: uuid.UUID, *, phone: bool = False) -> Job:
    capture = completed_capture(db, capture_id)
    model = (capture.metadata_ or {}).get("bundleFormat") == MODEL_FORMAT
    recipe = "model-reconstruct" if model else "photo-reconstruct"
    payload = JobCreate(recipe=recipe, params={} if model else PARAMS)
    if phone:
        return jobs.create_on_demand(db, capture_id, payload, retry_failed=True)
    existing = db.scalar(
        select(Job)
        .where(Job.capture_id == capture_id, Job.recipe == recipe)
        .order_by(Job.created_at)
    )
    if existing is not None:
        if existing.params != payload.params:
            raise ConflictError("capture already has a different reconstruction")
        return existing
    # Validation of untrusted archive contents runs in normalize, before any paid pose
    # or training stage. The API never downloads a multi-gigabyte capture into memory.
    return jobs.create_job(db, capture_id, payload)
