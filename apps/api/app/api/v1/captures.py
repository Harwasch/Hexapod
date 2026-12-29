from __future__ import annotations

import logging
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Query, Request, Response, status
from fastapi.responses import RedirectResponse
from sqlalchemy import func, update
from sqlalchemy.orm import sessionmaker

from app.api import gate
from app.api.deps import (
    DbSession,
    PhoneCaptureScope,
    PhoneRead,
    RequireBundlePartToken,
    RequireUploadToken,
    RequireWriteOrPhoneKey,
    RequireWriteToken,
    SettingsDep,
    Storage,
)
from app.models.base import utcnow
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
    CaptureRead,
    UploadWindow,
)
from app.schemas.common import Problem
from app.schemas.job import JobCreate, JobRead
from app.schemas.scene import (
    BundleDiff,
    BundleDiffQuery,
    SegmentCreate,
    SegmentRead,
    SegmentUpload,
    UploadProgress,
)
from app.services import (
    browser_scan,
    bundle_segments,
    capture_bundles,
    guest_scans,
    live_photos,
    phone_access,
    scan_build,
    upload_diff,
    worker_wake,
)
from app.services import captures as capture_service
from app.services import jobs as job_service
from app.services.phone_device import device_hash

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/captures", tags=["captures"])

#: The upload routes are the only ones that need a bucket, and say so in the contract.
STORAGE_RESPONSES: dict[int | str, dict[str, Any]] = {
    503: {"model": Problem, "description": "Object storage is not configured"}
}

Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0)]


@router.get("", response_model=list[CaptureRead], summary="List captures, newest first")
def list_captures(
    request: Request, db: DbSession, limit: Limit = 50, offset: Offset = 0
) -> list[CaptureRead]:
    return [
        capture_service.capture_to_read(c)
        for c in capture_service.list_captures(
            db, limit=limit, offset=offset, owners=gate.list_owners(request, db)
        )
    ]


@router.post(
    "",
    response_model=CaptureRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[RequireWriteToken],
    summary="Create a capture",
)
def create_capture(payload: CaptureCreate, db: DbSession) -> CaptureRead:
    return capture_service.capture_to_read(capture_service.create_capture(db, payload))


@router.get(
    "/{capture_id}",
    response_model=CaptureDetail,
    dependencies=[PhoneRead, PhoneCaptureScope],
    summary="Get a capture, its files and its jobs",
)
def get_capture(capture_id: uuid.UUID, db: DbSession) -> CaptureDetail:
    capture = capture_service.get_capture(db, capture_id)
    jobs = [job_service.job_to_read(j) for j in job_service.jobs_for_capture(db, capture.id)]
    return capture_service.capture_to_detail(capture, jobs)


@router.post(
    "/{capture_id}/files",
    response_model=CaptureFileUpload,
    status_code=status.HTTP_201_CREATED,
    dependencies=[RequireUploadToken],
    responses=STORAGE_RESPONSES,
    summary="Register a file and begin its upload",
)
def register_file(
    capture_id: uuid.UUID,
    payload: CaptureFileCreate,
    db: DbSession,
    storage: Storage,
    settings: SettingsDep,
) -> CaptureFileUpload:
    guest_scans.admit_file(db, capture_id, payload.bytes)
    result = capture_service.register_file(db, storage, capture_id, payload)
    capture = capture_service.get_capture(db, capture_id)
    if capture.metadata_.get("origin") == browser_scan.ORIGIN and payload.filename.startswith(
        "recording."
    ):
        try:
            browser_scan.recording_started(db, settings, capture_id)
        except Exception as exc:
            # Only its progress is missing: the scan is made when the recording is stored.
            db.rollback()
            logger.warning("No scan yet for %s (%s: %s)", capture_id, type(exc).__name__, exc)
    return result


@router.post(
    "/{capture_id}/upload-progress",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[RequireUploadToken],
    summary="Say how much of a browser recording is stored",
)
def report_upload(capture_id: uuid.UUID, value: UploadProgress, db: DbSession) -> None:
    """The page's own count, at most every 2 s, for the place's step bar. Never goes back."""
    db.execute(
        update(SceneScan)
        .where(
            SceneScan.capture_id == capture_id,
            SceneScan.method == browser_scan.UPLOADING,
            func.coalesce(SceneScan.upload_confirmed_bytes, 0) <= (value.confirmed_bytes or 0),
        )
        .values(
            upload_confirmed_bytes=value.confirmed_bytes,
            upload_bytes_per_second=value.bytes_per_second,
            upload_fraction=value.fraction,
            upload_reported_at=utcnow(),
        )
    )
    db.commit()


@router.post(
    "/{capture_id}/files/{file_id}/parts",
    response_model=UploadWindow,
    dependencies=[RequireBundlePartToken],
    responses=STORAGE_RESPONSES,
    summary="Presign the next window of parts",
)
def presign_parts(
    capture_id: uuid.UUID,
    file_id: uuid.UUID,
    payload: CaptureFilePartsRequest,
    db: DbSession,
    storage: Storage,
) -> UploadWindow:
    return capture_service.presign_parts(db, storage, capture_id, file_id, payload)


@router.post(
    "/{capture_id}/files/{file_id}/complete",
    response_model=CaptureFileRead,
    dependencies=[RequireBundlePartToken],
    responses=STORAGE_RESPONSES,
    summary="Complete a file's multipart upload",
)
def complete_file(
    capture_id: uuid.UUID,
    file_id: uuid.UUID,
    payload: CaptureFileComplete,
    db: DbSession,
    storage: Storage,
    settings: SettingsDep,
    background: BackgroundTasks,
) -> CaptureFileRead:
    file = capture_service.complete_file(db, storage, capture_id, file_id, payload)
    # Multipart completion has committed. A failed build may roll back its
    # own transaction and expire ORM objects, so freeze the upload reply first.
    result = capture_service.file_to_read(file)
    if file.capture.metadata_.get("bundleFormat") in capture_bundles.FORMATS:
        try:
            scan_build.archive_ready(db, capture_id, background)
        except Exception as exc:
            db.rollback()
            logger.warning("Scan build dispatch failed for %s (%s)", capture_id, type(exc).__name__)
    elif file.capture.metadata_.get("origin") == browser_scan.ORIGIN:
        try:
            browser_scan.recording_ready(db, settings, capture_id, background)
        except Exception as exc:
            # The recording is safe in storage; only its automatic build is missing.
            db.rollback()
            logger.warning(
                "Browser build dispatch failed for %s (%s: %s)", capture_id, type(exc).__name__, exc
            )
    return result


@router.post(
    "/{capture_id}/files/{file_id}/abort",
    response_model=CaptureFileRead,
    dependencies=[RequireUploadToken],
    responses=STORAGE_RESPONSES,
    summary="Abort a file's multipart upload",
)
def abort_file(
    capture_id: uuid.UUID, file_id: uuid.UUID, db: DbSession, storage: Storage
) -> CaptureFileRead:
    return capture_service.file_to_read(
        capture_service.abort_file(db, storage, capture_id, file_id)
    )


@router.post(
    "/{capture_id}/process",
    response_model=JobRead,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[RequireWriteToken],
    summary="Queue a pipeline run over a capture",
    description=(
        "Inserts a `not-started` job and returns it. Nothing runs here: the worker "
        "claims the row with a lease and executes the recipe."
    ),
)
def process_capture(
    capture_id: uuid.UUID, payload: JobCreate, db: DbSession, background: BackgroundTasks
) -> JobRead:
    job = job_service.create_job(db, capture_id, payload)
    # Committed: start the worker if it has stopped for want of work (worker_wake).
    worker_wake.schedule(background)
    return job_service.job_to_read(job)


@router.post(
    "/{capture_id}/handoff",
    response_model=CaptureHandoff,
    status_code=status.HTTP_201_CREATED,
    dependencies=[RequireWriteToken],
    summary="Mint a phone-upload link for this capture, and draw its QR code",
    description=(
        "Returns a short-lived token scoped to this capture's upload endpoints, the URL "
        "that carries it in its fragment, and that URL as an inline SVG QR code. The "
        "token is **not** the write token: it cannot create a capture, queue a job, or "
        "touch any other capture, and it expires. Minting one needs the write token."
    ),
)
def create_handoff(capture_id: uuid.UUID, db: DbSession, settings: SettingsDep) -> CaptureHandoff:
    return capture_service.create_handoff(db, settings, capture_id)


@router.get(
    "/{capture_id}/model.glb",
    status_code=status.HTTP_307_TEMPORARY_REDIRECT,
    response_class=RedirectResponse,
    summary="Download the finished textured mesh",
    responses={404: {"model": Problem}},
)
def download_model(capture_id: uuid.UUID, db: DbSession, storage: Storage) -> RedirectResponse:
    key = capture_service.latest_model_key(db, capture_id)
    return RedirectResponse(storage.presign_get(key, expires_in=15 * 60))


@router.get(
    "/{capture_id}/splat.ply",
    status_code=status.HTTP_307_TEMPORARY_REDIRECT,
    response_class=RedirectResponse,
    summary="Download the capture's finished splat as a .ply",
    description=(
        "Redirects to a short-lived signed URL for `canonical.ply` from the capture's "
        "latest finished run: the whole splat, east/north/up, before it was thinned "
        "and tiled for the map. Opens in SuperSplat, Scaniverse and most splat tools."
    ),
    responses={404: {"model": Problem}},
)
def download_splat(capture_id: uuid.UUID, db: DbSession, storage: Storage) -> RedirectResponse:
    key = capture_service.latest_splat_key(db, capture_id)
    return RedirectResponse(storage.presign_get(key, expires_in=15 * 60))


@router.put(
    "/bundles/{bundle_id}",
    response_model=CaptureRead,
    dependencies=[RequireWriteOrPhoneKey],
    summary="Begin or resume a capture bundle by a client-persisted UUID",
)
def begin_bundle(
    bundle_id: uuid.UUID,
    payload: CaptureCreate,
    db: DbSession,
    request: Request,
    settings: SettingsDep,
) -> CaptureRead:
    return capture_service.capture_to_read(
        capture_bundles.begin(
            db,
            bundle_id,
            payload,
            phone_settings=settings if request.state.api_credential == "phone" else None,
            device=device_hash(request),
            owner=gate.creator(request),
        )
    )


@router.post(
    "/bundles/{bundle_id}/diff",
    response_model=BundleDiff,
    dependencies=[RequireWriteOrPhoneKey],
    summary="Archive members and live items the server already holds for a scan",
)
def bundle_diff(
    bundle_id: uuid.UUID,
    payload: BundleDiffQuery,
    db: DbSession,
    storage: Storage,
    request: Request,
) -> BundleDiff:
    # Retry-safe. A positive reply protects its segments from cleanup.
    phone = request.state.api_credential == "phone"
    return upload_diff.diff(db, storage, bundle_id, payload, device_hash(request), phone=phone)


@router.put(
    "/bundles/{bundle_id}/segments/{segment_id}",
    response_model=SegmentUpload,
    dependencies=[RequireWriteOrPhoneKey],
    responses=STORAGE_RESPONSES,
    summary="Begin or recover one live segment of finished members while the scan records",
)
def begin_segment(
    bundle_id: uuid.UUID,
    segment_id: uuid.UUID,
    payload: SegmentCreate,
    db: DbSession,
    storage: Storage,
    request: Request,
    response: Response,
) -> SegmentUpload:
    if bundle_segments.photos_enabled():
        response.headers["X-Hex-Phone-Photos"] = "1"
    phone = request.state.api_credential == "phone"
    return bundle_segments.register(
        db, storage, bundle_id, segment_id, payload, device_hash(request), phone=phone
    )


@router.post(
    "/bundles/{bundle_id}/segments/{segment_id}/complete",
    response_model=SegmentRead,
    dependencies=[RequireWriteOrPhoneKey],
    responses=STORAGE_RESPONSES,
    summary="Finish one live segment for byte verification at the upload diff",
)
def complete_segment(
    bundle_id: uuid.UUID,
    segment_id: uuid.UUID,
    payload: CaptureFileComplete,
    db: DbSession,
    storage: Storage,
    request: Request,
    background: BackgroundTasks,
    settings: SettingsDep,
) -> SegmentRead:
    done = bundle_segments.finish(
        db,
        storage,
        bundle_id,
        segment_id,
        payload,
        device_hash(request),
        phone=request.state.api_credential == "phone",
        background=background,
    )
    if bundle_segments.photos_enabled():
        factory = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
        background.add_task(live_photos.publish, factory, storage, settings, bundle_id, segment_id)
    return done


@router.put(
    "/{capture_id}/bundle-upload",
    response_model=CaptureFileRead,
    dependencies=[RequireWriteOrPhoneKey, PhoneCaptureScope],
    responses=STORAGE_RESPONSES,
    summary="Register or recover the bundle archive's multipart upload",
)
def register_bundle(
    capture_id: uuid.UUID, payload: CaptureFileCreate, db: DbSession, storage: Storage
) -> CaptureFileRead:
    return capture_bundles.register(db, storage, capture_id, payload)


@router.post(
    "/{capture_id}/process-bundle",
    response_model=JobRead,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[RequireWriteOrPhoneKey, PhoneCaptureScope],
    summary="Queue or recover the bundle's reconstruction job",
)
def process_bundle(
    capture_id: uuid.UUID,
    db: DbSession,
    background: BackgroundTasks,
    request: Request,
    settings: SettingsDep,
) -> JobRead:
    if request.state.api_credential == "phone":
        phone_access.require_explicit_refine(request, settings)
        phone_access.check_run(db, capture_service.get_capture(db, capture_id))
    job = capture_bundles.process(db, capture_id, phone=request.state.api_credential == "phone")
    worker_wake.schedule(background)
    return job_service.job_to_read(job)
