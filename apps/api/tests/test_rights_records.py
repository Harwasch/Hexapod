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


def test_video_scope(db: Session, storage: S3Storage) -> None:
    from app.services import full_delete, privacy_records
    from app.services.errors import ConflictError

    good = submission(db, storage)
    bad = ScanRequest(
        name="Other", email=EMAIL, video_received_at=utcnow(), video_key=good.video_key
    )
    db.add(bad)
    db.commit()
    with pytest.raises(ConflictError):
        list(privacy_records.videos(storage, bad))
    with pytest.raises(ConflictError):
        full_delete.erase_requests(db, [bad], [storage], receipts=True)
    assert full_delete.erase_requests(db, [good], [], receipts=True) is None
    assert good.video_key and storage.head_object(good.video_key)
    good.video_received_at = None
    assert not list(privacy_records.videos(storage, good))


def test_raw_safety(
    settings: Settings, db: Session, storage: S3Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services import full_delete

    old = utcnow() - timedelta(days=400)
    now = utcnow()
    account = Account(settings={"rawDays": 90})
    db.add(account)
    db.flush()
    capture = Capture(
        owner_id=account.id,
        kind=CaptureKind.VIDEO,
        status=CaptureStatus.COMPLETE,
        created_at=old,
        slug=uuid4().hex,
        name="Source",
    )
    db.add(capture)
    db.flush()
    key = f"captures/{capture.id}/source/raw"
    file = CaptureFile(
        capture_id=capture.id,
        filename="raw",
        storage_key=key,
        status=UploadStatus.COMPLETE,
        created_at=now,
    )
    db.add(file)
    db.commit()
    storage.put_object(key, b"source", "video/mp4")

    def expire() -> int:
        db.flush()
        return full_delete.expire_raw(db, settings, [storage], now)["recordings"]

    assert expire() == 0
    file.created_at = old
    file.status = UploadStatus.IN_PROGRESS
    assert expire() == 0
    file.status = UploadStatus.COMPLETE
    capture.created_at = now
    assert expire() == 0
    capture.created_at = old
    capture.kind = CaptureKind.POINT_CLOUD
    assert expire() == 0
    capture.kind = CaptureKind.IMAGES
    capture.status = CaptureStatus.IN_PROGRESS
    assert expire() == 0
    capture.status = CaptureStatus.COMPLETE
    account.deleted_at = now
    assert expire() == 0
    account.deleted_at = None
    from app.models import Job

    job = Job(capture_id=capture.id, recipe="example", recipe_version="1")
    db.add(job)
    assert expire() == 0
    db.delete(job)
    file.storage_key = f"captures/{uuid4()}/source/raw"
    db.flush()
    assert full_delete.expire_raw(db, settings, [storage], now)["failedRecordings"] == 1
    file.storage_key = key
    with monkeypatch.context() as patch:
        patch.setattr(storage, "delete_object", lambda key: None)
        db.flush()
        assert full_delete.expire_raw(db, settings, [storage], now)["failedRecordings"] == 1
    assert storage.head_object(key)
    assert expire() == 1
    assert not storage.head_object(key)


def test_records_closed_without_operator(
    rights: TestClient, settings: Settings, storage: S3Storage
) -> None:
    settings.api_write_token = None
    rights.app.dependency_overrides[get_storage] = lambda: storage  # type: ignore[attr-defined]
    assert (
        rights.post(
            P + "/records", json={"action": "find", "email": EMAIL, "reason": "request"}
        ).status_code
        == 403
    )


def test_upload_listing(storage: S3Storage, monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import Mock

    from botocore.exceptions import ClientError

    prefix = f"scan-requests/{uuid4()}/"
    calls = Mock(return_value={})
    monkeypatch.setattr(storage._client, "list_multipart_uploads", calls)
    for invalid in ("", prefix.rstrip("/")):
        with pytest.raises(ValueError):
            storage.abort_under(invalid)
    calls.assert_not_called()
    calls.return_value = {"IsTruncated": True}
    assert not storage.abort_under(prefix)
    abort = Mock()
    monkeypatch.setattr(storage, "abort_multipart", abort)
    calls.side_effect = [{"Uploads": [{"Key": "other/object", "UploadId": "part"}]}, {}]
    assert not storage.abort_under(prefix)
    abort.assert_not_called()
    upload = {"Uploads": [{"Key": prefix + "clip", "UploadId": "part"}]}
    calls.side_effect = [upload, upload, {}]
    assert not storage.abort_under(prefix)
    abort.assert_called_once_with(prefix + "clip", "part")
    calls.side_effect = [upload, {}]
    abort.side_effect = ClientError({"Error": {"Code": "NoSuchUpload"}}, "AbortMultipartUpload")
    assert storage.abort_under(prefix)
    calls.side_effect = [upload, {}]
    abort.side_effect = ClientError({"Error": {"Code": "AccessDenied"}}, "AbortMultipartUpload")
    with pytest.raises(ClientError):
        storage.abort_under(prefix)


def test_raw_bundle(settings: Settings, db: Session, storage: S3Storage) -> None:
    from app.models import BundleSegment
    from app.models.scene import Scene, SceneScan
    from app.services import full_delete

    now = utcnow()
    old = now - timedelta(days=100)
    account = Account(settings={"rawDays": 90})
    other = Account()
    db.add_all([account, other])
    db.flush()
    place = Scene(name="Other", owner_id=other.id)
    db.add(place)
    db.flush()
    scan = SceneScan(scene_id=place.id)
    db.add(scan)
    db.flush()
    capture = Capture(
        owner_id=account.id,
        slug=f"hex-{scan.id}",
        name="Recording",
        kind=CaptureKind.VIDEO,
        status=CaptureStatus.COMPLETE,
        created_at=old,
    )
    db.add(capture)
    db.flush()
    key = f"captures/bundles/{scan.id}/live/part"
    raw = f"captures/{capture.id}/source/clip"
    segment = BundleSegment(
        bundle_id=scan.id,
        storage_key=key,
        members=[],
        bytes=5,
        status=UploadStatus.COMPLETE,
        created_at=old,
    )
    file = CaptureFile(
        capture_id=capture.id,
        filename="clip",
        storage_key=raw,
        status=UploadStatus.COMPLETE,
        created_at=old,
    )
    db.add_all([segment, file])
    db.commit()
    for path in (key, raw):
        storage.put_object(path, b"video", "video/mp4")

    def expire() -> int:
        db.flush()
        return full_delete.expire_raw(db, settings, [storage], now)["recordings"]

    db.flush()
    assert full_delete.expire_raw(db, settings, [storage], now)["failedRecordings"] == 1
    assert storage.head_object(key) and storage.head_object(raw)
    place.owner_id = account.id
    segment.status = UploadStatus.IN_PROGRESS
    assert expire() == 0
    segment.status = UploadStatus.COMPLETE
    segment.created_at = now
    assert expire() == 0
    segment.created_at = old
    segment.storage_key = f"captures/bundles/{uuid4()}/live/part"
    db.flush()
    assert full_delete.expire_raw(db, settings, [storage], now)["failedRecordings"] == 1
    segment.storage_key = key
    assert expire() == 1
    assert not db.scalar(select(BundleSegment))
    assert not storage.head_object(key) and not storage.head_object(raw)
    assert db.get(Capture, capture.id)


@pytest.mark.parametrize("scope", ["account", "place", "scan", "bundle"])
def test_capture_path(
    rights: TestClient, settings: Settings, db: Session, storage: S3Storage, scope: str
) -> None:
    from app.models.scene import Scene, SceneScan
    from app.services import place_retention
    from tests.test_privacy import home
    from tests.test_rights_deletion import Fake

    h = login(rights, "first")
    org = home(rights, h)
    capture = Capture(owner_id=org, slug=uuid4().hex, name="Clip", kind=CaptureKind.VIDEO)
    db.add(capture)
    db.flush()
    key = f"captures/{uuid4()}/source/clip"
    db.add(
        CaptureFile(
            capture_id=capture.id, filename="clip", storage_key=key, status=UploadStatus.COMPLETE
        )
    )
    storage.put_object(key, b"video", "video/mp4")
    if scope != "account":
        place = Scene(name="Source", owner_id=org)
        db.add(place)
        db.flush()
        scan = SceneScan(scene_id=place.id, capture_id=capture.id, stopped_at=utcnow())
        db.add(scan)
        db.flush()
        if scope == "bundle":
            place.owner_id = home(rights, login(rights, "other"))
            capture.slug = f"hex-{scan.id}"
            capture.files[0].storage_key = f"captures/{capture.id}/source/clip"
        elif scope == "scan":
            place_retention.delete_scan(db, scan)
        else:
            place_retention.delete_place(db, place)
    db.commit()
    if scope in ("account", "bundle"):
        assert rights.post(P, headers=h, json={"type": "delete"}).is_success
    result = place_retention.purge(
        db,
        utcnow() + timedelta(days=8),
        write=True,
        settings=settings,
        stores=[storage],
        eraser=Fake(),
    )
    assert (
        result[
            {
                "account": "failedAccounts",
                "place": "failedPlaces",
                "scan": "failedScans",
                "bundle": "failedAccounts",
            }[scope]
        ]
        == 1
    )
    assert storage.head_object(key)
