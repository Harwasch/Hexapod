import io
import zipfile
from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import (
    Capture,
    CaptureFile,
    CaptureKind,
    CaptureStatus,
    Report,
    ScanRequest,
    UploadStatus,
)
from app.models.account import Account, DeletionReceipt
from app.models.base import utcnow
from app.storage import S3Storage, get_storage
from tests.test_organizations import login
from tests.test_privacy import P
from tests.test_privacy import rights as rights
from tests.test_privacy import settings as settings
from tests.test_scan_lockdown import bearer

EMAIL = "visitor@example.com"


def submission(db: Session, storage: S3Storage) -> ScanRequest:
    row = ScanRequest(name="Visitor", email=EMAIL, video_received_at=utcnow())
    db.add(row)
    db.flush()
    row.video_key = f"scan-requests/{row.id}/video.mp4"
    storage.put_object(row.video_key, b"visitor recording", "video/mp4")
    return row


def test_staff_records(
    rights: TestClient,
    settings: Settings,
    db: Session,
    storage: S3Storage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = P + "/records"
    rights.app.dependency_overrides[get_storage] = lambda: storage  # type: ignore[attr-defined]
    op = bearer(settings.api_write_token or "")
    row = submission(db, storage)
    report = Report(email=EMAIL, reason="Help")
    other = Report(email="other@example.com", reason="Other")
    lost = ScanRequest(name="Orphan", email=EMAIL)
    other_request = ScanRequest(name="Other", email="other@example.com")
    db.add_all([report, other, lost, other_request])
    db.commit()
    extra = f"scan-requests/{lost.id}/extra"
    storage.put_object(extra, b"part", "video/mp4")
    data = {"email": EMAIL.upper(), "reason": "Customer request"}
    for h in [{}, login(rights, "someone")]:
        for action in ["find", "export", "delete"]:
            assert not rights.post(url, headers=h, json=dict(data, action=action)).is_success
    assert not rights.post(url, headers=op, json={"action": "delete", "email": EMAIL}).is_success
    found = rights.post(url, headers=op, json=dict(data, action="find"))
    assert found.is_success and "no-store" in found.headers["cache-control"]
    assert str(row.id) in found.text and str(report.id) in found.text and "Other" not in found.text
    archive = rights.post(url, headers=op, json=dict(data, action="export"))
    with zipfile.ZipFile(io.BytesIO(archive.content)) as z:
        assert b"visitor recording" in [z.read(n) for n in z.namelist()]
    with monkeypatch.context() as patch:
        patch.setattr(storage, "delete_object", lambda key: None)
        assert rights.post(url, headers=op, json=dict(data, action="delete")).status_code == 409
    assert db.scalar(select(ScanRequest)) and not db.scalar(select(DeletionReceipt))
    assert rights.post(url, headers=op, json=dict(data, action="delete")).is_success
    db.expire_all()
    assert list(db.scalars(select(Report))) == [other]
    assert list(db.scalars(select(ScanRequest))) == [other_request]
    assert not storage.list_objects("scan-requests/").objects
    assert len(list(db.scalars(select(DeletionReceipt)))) == 3


def test_retention(settings: Settings, db: Session, storage: S3Storage) -> None:
    from app.services import full_delete

    old = utcnow() - timedelta(days=31)
    request = submission(db, storage)
    request.created_at = old
    keys = []
    for days in [None, 30, 90, 365]:
        account = Account(settings={} if days is None else {"rawDays": days})
        db.add(account)
        db.flush()
        upload = Capture(
            owner_id=account.id,
            kind=CaptureKind.VIDEO,
            status=CaptureStatus.COMPLETE,
            created_at=old,
            slug=uuid4().hex,
            name="Raw",
        )
        db.add(upload)
        db.flush()
        key = f"captures/{upload.id}/raw.mov"
        db.add(
            CaptureFile(
                capture_id=upload.id,
                filename="raw.mov",
                storage_key=key,
                status=UploadStatus.COMPLETE,
                created_at=old,
            )
        )
        storage.put_object(key, b"raw", "video/mp4")
        keys.append(key)
    db.commit()
    settings.data_export = False
    assert full_delete.expire_raw(db, settings, [storage], utcnow()) == {}
    assert all(storage.head_object(k) for k in keys)
    settings.data_export = True
    assert full_delete.expire_raw(db, settings, [storage], utcnow()) == {
        "recordings": 1,
        "requests": 0,
    }
    assert [bool(storage.head_object(k)) for k in keys] == [True, False, True, True]
    assert db.scalar(select(ScanRequest))
    settings.request_retention_days = 30
    assert full_delete.expire_raw(db, settings, [storage], utcnow()) == {
        "recordings": 0,
        "requests": 1,
    }
    db.commit()
    assert not db.scalar(select(ScanRequest)) and not storage.list_objects("scan-requests/").objects
    assert len(list(db.scalars(select(CaptureFile)))) == 3
    assert len(list(db.scalars(select(Capture)))) == 4


def test_multipart_request(
    db: Session, storage: S3Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services import full_delete

    row = ScanRequest(email=EMAIL, name="Recording")
    db.add(row)
    db.commit()
    prefix = f"scan-requests/{row.id}/"
    other = "scan-requests/" + str(uuid4()) + "/"
    for root in (prefix, other):
        storage.create_multipart(root + "clip", "video/mp4")
    with monkeypatch.context() as patch:
        patch.setattr(storage, "abort_multipart", lambda *args: None)
        assert full_delete.erase_requests(db, [row], [storage], receipts=True) is None
        assert not db.scalar(select(DeletionReceipt))
    assert full_delete.erase_requests(db, [row], [storage], receipts=True)
    db.commit()
    uploads = storage._client.list_multipart_uploads(Bucket=storage._bucket)
    assert [item["Key"] for item in uploads["Uploads"]] == [other + "clip"]
