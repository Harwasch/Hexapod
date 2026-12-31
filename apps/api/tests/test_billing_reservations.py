"""Limited reservations and late completions."""

from datetime import timedelta
from uuid import uuid4

from botocore.exceptions import ClientError
from sqlalchemy.orm import Session

from app.models.account import Account
from app.models.base import utcnow
from app.services import usage
from app.services.ratelimit import RateLimited
from tests.test_billing_limits import options


def test_video_reservation_released(db: Session) -> None:
    from unittest.mock import Mock

    from app.models.scan_request import ScanRequest

    a = Account(kind="team")
    db.add(a)
    db.flush()
    row = ScanRequest(
        owner_id=a.id,
        video_bytes=500,
        name="a",
        email="a@example.com",
        video_key="k",
        video_upload_id="u",
        created_at=utcnow() - timedelta(days=400),
    )
    db.add(row)
    db.commit()
    db.info["billing"] = options()
    from app.services import captures, guest_scans

    store = Mock()
    assert usage.stored_bytes(db, a.id) == 0
    assert captures.expire_stale_uploads(db, store, limit=100) == 1
    store.abort_multipart.assert_called_once_with("k", "u")
    assert row.video_bytes is None and row.video_upload_id is None
    guest_scans.expire(db, write=True)
    assert usage.stored_bytes(db, a.id) == 0


def test_plain_upload_reservation_released(db: Session) -> None:
    from unittest.mock import Mock

    from sqlalchemy import update

    from app.models import Capture, CaptureFile
    from app.models.enums import CaptureKind
    from app.schemas.capture import CaptureFileCreate
    from app.services import captures

    a = Account(kind="team")
    db.add(a)
    db.flush()
    c = Capture(owner_id=a.id, slug=uuid4().hex, name="scan", kind=CaptureKind.VIDEO)
    db.add(c)
    db.commit()
    store = Mock()
    store.create_multipart.return_value = "u"
    store.presign_part.return_value = "https://example.com"
    db.info["billing"] = options()
    captures.register_file(db, store, c.id, CaptureFileCreate(filename="a.mp4", bytes=700))
    db.commit()
    db.execute(update(CaptureFile).values(updated_at=utcnow() - timedelta(days=60)))
    db.commit()
    db.info.pop("billing")
    assert captures.expire_stale_uploads(db, store) == 0
    store.abort_multipart.assert_not_called()
    db.info["billing"] = options()
    assert captures.expire_stale_uploads(db, store, limit=100) == 1
    store.abort_multipart.assert_called_once()
    assert usage.stored_bytes(db, a.id) == 0


def test_resume_recounts(db: Session) -> None:
    import pytest

    from app.models import Capture, CaptureFile
    from app.models.enums import CaptureKind, UploadStatus
    from app.schemas.capture import CaptureFileComplete, CaptureFileCreate, CaptureFilePartsRequest
    from app.services import capture_bundles, captures
    from app.services.errors import InvalidInputError
    from tests.test_billing_access import storage

    db.info["billing"] = options()
    a = Account(plan="team")
    db.add(a)
    db.flush()
    c = Capture(owner_id=a.id, slug=uuid4().hex, name="recording", kind=CaptureKind.VIDEO)
    db.add(c)
    db.commit()
    store = storage()
    store.complete_multipart.return_value.size = 10
    store.complete_multipart.return_value.etag = "test"
    payload = CaptureFileCreate(filename="a.mp4", bytes=10)

    def start() -> CaptureFile:
        return db.get_one(CaptureFile, captures.register_file(db, store, c.id, payload).file.id)

    first = start()
    first.updated_at = utcnow() - timedelta(days=2)
    db.commit()
    assert usage.stored_bytes(db, a.id) == 0
    second = start()
    end = CaptureFileComplete.model_validate({"parts": [{"partNumber": 1, "etag": "part"}]})
    with pytest.raises(RateLimited):
        captures.complete_file(db, store, c.id, first.id, end)
    with pytest.raises(RateLimited):
        captures.presign_parts(
            db,
            store,
            c.id,
            first.id,
            CaptureFilePartsRequest.model_validate({"firstPartNumber": 1, "count": 1}),
        )
    store.complete_multipart.assert_not_called()
    store.abort_multipart.assert_not_called()
    first.status = UploadStatus.ABORTED
    db.commit()
    with pytest.raises(RateLimited):
        capture_bundles.restart(db, store, c, first, payload)
    first.status = UploadStatus.IN_PROGRESS
    first.updated_at = utcnow()
    second.status = UploadStatus.ABORTED
    db.commit()
    store.complete_multipart.side_effect = ClientError(
        {"Error": {"Code": "InvalidPart"}}, "Multipart"
    )
    with pytest.raises(InvalidInputError):
        captures.complete_file(db, store, c.id, first.id, end)
    assert usage.stored_bytes(db, a.id) == 0
    store.complete_multipart.side_effect = None
    captures.complete_file(db, store, c.id, first.id, end)
    assert usage.stored_bytes(db, a.id) == 10
    assert first.status == UploadStatus.COMPLETE


def test_video_retry(db: Session) -> None:
    import pytest

    from app.models.scan_request import ScanRequest
    from app.services import request_videos as videos
    from app.services.errors import InvalidInputError
    from tests.test_billing_access import storage

    s = options()
    db.info["billing"] = s
    a = Account(plan="team")
    db.add(a)
    db.flush()
    store = storage()
    token = uuid4().hex
    r = ScanRequest(
        owner_id=a.id,
        name="a",
        email="a@example.com",
        video_key="k",
        video_bytes=10,
        video_upload_id="u",
        video_token_hash=videos.digest(token),
    )
    db.add(r)
    db.commit()
    assert usage.stored_bytes(db, a.id) == 10
    from app.schemas.scan_request import VideoStart

    payload = VideoStart(token=token, size=10)
    store.presign_part.side_effect = ClientError({"Error": {"Code": "InvalidPart"}}, "Multipart")
    with pytest.raises(InvalidInputError):
        videos.start(db, store, payload)
    assert usage.stored_bytes(db, a.id) == 0 and r.video_upload_id is None
    store.presign_part.side_effect = None
    videos.start(db, store, payload)
    store.complete_multipart.side_effect = ClientError(
        {"Error": {"Code": "InvalidPart"}}, "Multipart"
    )
    with pytest.raises(InvalidInputError):
        videos.finish(db, store, token, ["p"])
    assert usage.stored_bytes(db, a.id) == 0
    store.complete_multipart.side_effect = None
    store.complete_multipart.return_value.size = 9
    r.video_key = "k"
    r.video_upload_id = "next"
    r.video_bytes = 10
    db.commit()
    with pytest.raises(InvalidInputError):
        videos.finish(db, store, token, ["p"])
    assert usage.stored_bytes(db, a.id) == 0 and r.video_bytes is None
    r.video_bytes = 10
    r.video_key = "k"
    r.video_upload_id = "retry"
    r.updated_at = utcnow() - timedelta(days=2)
    db.commit()
    assert usage.stored_bytes(db, a.id) == 0
    s.billing_plans["team"].storage_bytes = 9
    with pytest.raises(RateLimited):
        videos.finish(db, store, token, ["p"])
    assert r.video_upload_id == "retry" and r.video_received_at is None
    s.billing_plans["team"].storage_bytes = 10
    store.complete_multipart.return_value.size = 10
    videos.finish(db, store, token, ["p"])
    assert usage.stored_bytes(db, a.id) == 10


def test_video_sweep(db: Session) -> None:
    from app.models.scan_request import ScanRequest
    from app.services import captures
    from tests.test_billing_access import storage

    owner = Account()
    db.add(owner)
    db.flush()
    old = utcnow() - timedelta(days=2)
    for name, received, stamp in (
        ("done", old, old),
        ("active", None, utcnow()),
        ("idle", None, old),
    ):
        db.add(
            ScanRequest(
                name=name,
                owner_id=owner.id,
                email="video@example.com",
                video_key=name,
                video_bytes=5,
                video_upload_id=name if received is None else None,
                video_received_at=received,
                updated_at=stamp,
            )
        )
    db.commit()
    store = storage()
    assert captures.expire_stale_uploads(db, store) == 0
    db.info["billing"] = options()
    assert usage.stored_bytes(db, owner.id) == 10
    assert captures.expire_stale_uploads(db, store) == 1
    store.abort_multipart.assert_called_once_with("idle", "idle")
    assert usage.stored_bytes(db, owner.id) == 10


def test_late_parallel(db: Session) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from app.models.scan_request import ScanRequest
    from app.services import request_videos as videos
    from tests.test_billing_access import storage

    owner = Account(plan="team")
    db.add(owner)
    db.flush()
    old = utcnow() - timedelta(days=2)
    links = [uuid4().hex, uuid4().hex]
    for key in links:
        db.add(
            ScanRequest(
                owner_id=owner.id,
                name="a",
                email="a@example.com",
                video_key="k",
                video_upload_id="u",
                video_token_hash=videos.digest(key),
                video_bytes=6,
                updated_at=old,
            )
        )
    db.commit()
    barrier = Barrier(2)
    engine = db.get_bind()

    def finish(key: str) -> bool:
        with Session(engine) as tx:
            tx.info["billing"] = options()
            store = storage()
            store.complete_multipart.return_value.size = 6
            tx.connection()
            barrier.wait()
            try:
                videos.finish(tx, store, key, ["part"])
                return True
            except RateLimited:
                store.abort_multipart.assert_not_called()
                store.complete_multipart.assert_not_called()
                return False

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(finish, links)) == [False, True]
    assert usage.stored_bytes(db, owner.id) == 6
