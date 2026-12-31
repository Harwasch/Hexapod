"""A quick video of the space, sent from a phone and kept with a scan request.

The person who asked for a scan gets a private link. Its token is 192 random bits, stored only
as a hash, and opens nothing but this: sending one video, and asking whether it is in. The video
goes straight from the phone to the private bucket in parts and is read back only with the write
token. It stays as long as the request does (requests are kept until the person asks for theirs
to be deleted); the 24-hour rule for unsaved visitor scans is about places and never sees it.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import ColumnElement, select
from sqlalchemy.orm import Session

from app.models.account import GUEST_ACCOUNT_ID, Account, Person
from app.models.scan_request import ScanRequest
from app.schemas.scan_request import VideoStart, VideoUpload
from app.services import audit, usage
from app.services.errors import ConflictError, GoneError, InvalidInputError, NotFoundError
from app.storage import ObjectStorage
from app.storage.base import MultipartPart, finish_upload, invalid_multipart

logger = logging.getLogger("twin.request_videos")

#: How long a link takes a video. Someone may only get to the place at the weekend.
LINK_LIFE = timedelta(days=14)
#: A part a phone on a poor connection can send in one go; 1 GB is then 63 of them.
PART_BYTES = 16 * 1024 * 1024
#: Long enough for the last part of a big video on a slow connection.
URL_LIFE_S = 6 * 3600
EXTENSIONS = {"video/mp4": "mp4", "video/quicktime": "mov", "video/webm": "webm"}


def new_token() -> str:
    return secrets.token_urlsafe(24)


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def available() -> ColumnElement[bool]:
    """A phone can open its private link without an organization session."""
    active = select(Account.id).where(Account.deleted_at.is_(None), Account.suspended_at.is_(None))
    people = select(Person.id).where(Person.deleted_at.is_(None))
    return (ScanRequest.owner_id.is_(None) | ScanRequest.owner_id.in_(active)) & (
        ScanRequest.requested_by.is_(None) | ScanRequest.requested_by.in_(people)
    )


def _request(db: Session, token: str, *, selected: UUID | None, lock: bool = False) -> ScanRequest:
    query = select(ScanRequest).where(ScanRequest.video_token_hash == digest(token), available())
    if selected is not None:
        query = query.where(ScanRequest.owner_id == selected)
    row = db.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise NotFoundError("video link", "given")
    if row.video_received_at is None and datetime.now(tz=UTC) - row.created_at > LINK_LIFE:
        raise GoneError("This link has ended.")
    return row


def received(db: Session, token: str, *, selected: UUID | None = None) -> bool:
    return _request(db, token, selected=selected).video_received_at is not None


def _abandon(storage: ObjectStorage, row: ScanRequest) -> None:
    """Drops an upload that never finished, so a request holds at most one."""
    if row.video_key and row.video_upload_id:
        try:
            storage.abort_multipart(row.video_key, row.video_upload_id)
        except Exception as error:  # already gone at the provider
            logger.warning("abort of a request video failed (%s)", type(error).__name__)
    row.video_upload_id = None


def start(
    db: Session, storage: ObjectStorage, payload: VideoStart, *, selected: UUID | None = None
) -> VideoUpload:
    """Opens the upload, or opens it afresh: a phone that starts again sends the whole video."""
    row = _request(db, payload.token, selected=selected, lock=True)
    if row.video_received_at is not None:
        raise ConflictError("This request already has its video.")
    if row.owner_id:
        usage.admit_storage(db, row.owner_id, payload.size, video_id=row.id)
    _abandon(storage, row)
    extension = EXTENSIONS.get(payload.type, "mp4")
    kind = payload.type if payload.type in EXTENSIONS else "video/mp4"
    key = f"scan-requests/{row.id}/video.{extension}"
    if usage.billing_settings(db) is not None:
        # Starting over is distinct from retrying completion of this upload.
        from uuid import uuid4

        key = f"scan-requests/{row.id}/{uuid4()}/video.{extension}"
    try:
        upload_id = storage.create_multipart(key, kind)
        row.video_key, row.video_upload_id, row.video_bytes = key, upload_id, payload.size
        urls = []
        for number, at in enumerate(range(0, payload.size, PART_BYTES), 1):
            length = min(PART_BYTES, payload.size - at)
            # The length is signed, so a link can't be used to store more than it said.
            urls.append(
                storage.presign_part(
                    key, upload_id, number, content_length=length, expires_in=URL_LIFE_S
                )
            )
    except Exception as error:
        if usage.billing_settings(db) is None or not invalid_multipart(error):
            raise
        _release(storage, row)
        db.commit()
        raise InvalidInputError("Upload incomplete. Please send it again.") from None
    audit.record(db, row.owner_id or GUEST_ACCOUNT_ID, "request.video.started", row.id)
    db.commit()
    return VideoUpload(size=PART_BYTES, urls=urls)


def finish(
    db: Session,
    storage: ObjectStorage,
    token: str,
    etags: list[str],
    *,
    selected: UUID | None = None,
) -> None:
    row = _request(db, token, selected=selected, lock=True)
    if row.video_received_at is not None:
        return  # the answer to the first try was lost on the way
    if not row.video_key or not row.video_upload_id:
        raise ConflictError("No video is on its way for this request.")
    if row.owner_id:
        usage.admit_storage(db, row.owner_id, row.video_bytes, video_id=row.id)
    parts = [MultipartPart(number, etag) for number, etag in enumerate(etags, 1)]
    try:
        stored = finish_upload(
            storage,
            row.video_key,
            row.video_upload_id,
            parts,
            retryable=usage.billing_settings(db) is not None,
        )
    except Exception as error:
        if usage.billing_settings(db) is not None:
            if not invalid_multipart(error):
                raise
            _release(storage, row)
            db.commit()
        logger.warning("a request video could not be completed (%s)", type(error).__name__)
        raise InvalidInputError("The video did not arrive whole. Please send it again.") from error
    row.video_upload_id = None
    if stored.size != row.video_bytes:
        try:
            storage.delete_object(row.video_key)
        finally:
            if usage.billing_settings(db) is not None:
                row.video_bytes = None
                db.commit()
        if usage.billing_settings(db) is None:
            db.commit()
        raise InvalidInputError("The video did not arrive whole. Please send it again.")
    row.video_received_at = datetime.now(tz=UTC)
    audit.record(db, row.owner_id or GUEST_ACCOUNT_ID, "request.video.received", row.id)
    db.commit()


def _release(storage: ObjectStorage, row: ScanRequest) -> None:
    _abandon(storage, row)
    row.video_bytes = None


def expire_stale(db: Session, storage: ObjectStorage, now: datetime, limit: int) -> int:
    from app.services.captures import STALE_UPLOAD

    rows = db.scalars(
        select(ScanRequest)
        .where(
            ScanRequest.video_received_at.is_(None),
            ScanRequest.video_upload_id.is_not(None),
            (ScanRequest.updated_at < now - STALE_UPLOAD)
            | (ScanRequest.created_at < now - LINK_LIFE),
        )
        .order_by(ScanRequest.updated_at)
        .limit(limit)
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    ).all()
    for row in rows:
        _release(storage, row)
    if rows:
        db.commit()
    return len(rows)
