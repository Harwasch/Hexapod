"""One expired or abandoned bundle upload must never block another (capture dd63bf25)."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.models import CaptureFile
from app.models.enums import CaptureKind, UploadStatus
from app.schemas.capture import CaptureCreate, CaptureFileCreate, CaptureFilePartsRequest
from app.services import capture_bundles, captures
from app.services.errors import GoneError
from app.storage import S3Storage

ARCHIVE = CaptureFileCreate(
    filename="capture.hexcap", content_type=capture_bundles.CONTENT_TYPE, bytes=378_000_000
)


def bundle(db: Session, storage: S3Storage) -> tuple[uuid.UUID, CaptureFile]:
    capture = capture_bundles.begin(
        db, uuid.uuid4(), CaptureCreate(name="Walk", kind=CaptureKind.VIDEO)
    )
    read = capture_bundles.register(db, storage, capture.id, ARCHIVE)
    file = db.get(CaptureFile, read.id)
    assert file and file.status is UploadStatus.IN_PROGRESS
    return capture.id, file


def age(db: Session, file: CaptureFile, hours: float) -> None:
    then = datetime.now(tz=UTC) - timedelta(hours=hours)
    db.execute(update(CaptureFile).where(CaptureFile.id == file.id).values(updated_at=then))
    db.commit()
    db.refresh(file)


def presign(db: Session, storage: S3Storage, capture: uuid.UUID, file: CaptureFile) -> None:
    captures.presign_parts(
        db, storage, capture, file.id, CaptureFilePartsRequest(first_part_number=1, count=1)
    )


def test_a_silent_upload_expires_with_a_terminal_error_and_can_restart(
    db: Session, storage: S3Storage
) -> None:
    zombie_capture, zombie = bundle(db, storage)
    presign(db, storage, zombie_capture, zombie)
    age(db, zombie, 23)
    presign(db, storage, zombie_capture, zombie)  # still alive, and activity renews it
    age(db, zombie, 25)
    with pytest.raises(GoneError) as error:
        presign(db, storage, zombie_capture, zombie)
    assert error.value.code == "upload_expired"
    db.refresh(zombie)
    assert zombie.status is UploadStatus.ABORTED and zombie.upload_id is None
    with pytest.raises(GoneError):
        presign(db, storage, zombie_capture, zombie)
    # A manual retry with the same bundle id restarts the same row.
    again = capture_bundles.register(db, storage, zombie_capture, ARCHIVE)
    assert again.id == zombie.id and again.status is UploadStatus.IN_PROGRESS
    db.refresh(zombie)
    assert zombie.upload_id and zombie.parts_completed == 0
    presign(db, storage, zombie_capture, zombie)


def test_any_new_bundle_sweeps_other_stale_uploads(db: Session, storage: S3Storage) -> None:
    _, stale = bundle(db, storage)
    age(db, stale, 48)
    fresh_capture, fresh = bundle(db, storage)
    presign(db, storage, fresh_capture, fresh)
    db.refresh(stale)
    assert stale.status is UploadStatus.ABORTED
    assert captures.expire_stale_uploads(db, storage) == 0


def test_a_rebuilt_archive_of_another_size_restarts_the_upload(
    db: Session, storage: S3Storage
) -> None:
    capture, file = bundle(db, storage)
    smaller = ARCHIVE.model_copy(update={"bytes": 120_000_000})
    again = capture_bundles.register(db, storage, capture, smaller)
    assert again.id == file.id and again.bytes == 120_000_000
    assert again.status is UploadStatus.IN_PROGRESS


def test_sweep_locks_only_bundle_uploads_until_the_batch_finishes() -> None:
    from unittest.mock import MagicMock

    from sqlalchemy import create_engine

    session = MagicMock()
    session.scalars.return_value.all.return_value = []
    captures.expire_stale_uploads(session, MagicMock())
    stmt = session.scalars.call_args.args[0]
    dialect = create_engine("postgresql+psycopg://").dialect
    sql = str(stmt.compile(dialect=dialect))
    assert "FOR UPDATE SKIP LOCKED" in sql and "JOIN captures" in sql
    assert "bundleFormat" in stmt.compile().params.values()


def test_completion_locks_the_parent_before_the_multipart() -> None:
    from unittest.mock import MagicMock

    session = MagicMock()
    capture, key = uuid.uuid4(), uuid.uuid4()
    session.get.return_value = CaptureFile(id=key, capture_id=capture)
    captures.get_file(session, capture, key)
    # Registration locks the capture first. Reversing the order could deadlock
    # after object storage has already committed the final bytes.
    assert session.mock_calls[0][0] == "execute"
    assert "FOR UPDATE" in str(session.execute.call_args.args[0])
    session.get.assert_called_once_with(CaptureFile, key, with_for_update=True)
