"""Complete the same upload after a missing storage response."""

from unittest.mock import Mock
from uuid import uuid4

import boto3
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.storage import S3Storage
from tests.conftest import WORKER_BUCKET
from tests.test_bundle_segments import DATA, DEPTH, phone, scan, ustar
from tests.test_bundle_segments import api as api
from tests.test_phone_app_access import BUNDLE, FILE
from tests.test_request_videos import ask, deliver, start
from tests.test_request_videos import client as client
from tests.test_scan_requests import URL
from tests.test_team_exit import state


def retry(
    api: TestClient,
    db: Session,
    storage: S3Storage,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
    headers: dict[str, str],
    body: dict[str, object],
    after: bool,
) -> None:
    config = state(api).settings
    monkeypatch.setattr(config, "organizations", True)
    monkeypatch.setattr(config, "billing", "test")
    original = storage.complete_multipart

    def unavailable(*args: object) -> None:
        if after:
            original(*args)  # type: ignore[arg-type]
        raise TimeoutError

    attempt = Mock(side_effect=unavailable)
    monkeypatch.setattr(storage, "complete_multipart", attempt)
    reply = api.post(path, json=body, headers=headers)
    assert reply.status_code == 503 and int(reply.headers["Retry-After"]) > 0
    attempt.assert_called_once()
    db.rollback()
    if after:
        # Some providers no longer recognize the upload id after the write.
        from botocore.exceptions import ClientError

        attempt.side_effect = ClientError(
            {"Error": {"Code": "NoSuchUpload"}}, "CompleteMultipartUpload"
        )
    else:
        attempt.side_effect = original
    again = api.post(path, json=body, headers=headers)
    assert again.is_success
    assert attempt.call_args_list[0] == attempt.call_args_list[1]


def parts(key: str, upload_id: str, content: bytes) -> dict[str, object]:
    etag = boto3.client("s3", region_name="us-east-1").upload_part(
        Bucket=WORKER_BUCKET, Key=key, UploadId=upload_id, PartNumber=1, Body=content
    )["ETag"]
    return {"parts": [{"partNumber": 1, "etag": etag}]}


@pytest.mark.parametrize("after", [True, False])
def test_archive(
    api: TestClient, db: Session, storage: S3Storage, monkeypatch: pytest.MonkeyPatch, after: bool
) -> None:
    h = phone()
    cid = api.put(f"/api/v1/captures/bundles/{uuid4()}", headers=h, json=BUNDLE).json()["id"]
    file = api.put(f"/api/v1/captures/{cid}/bundle-upload", headers=h, json=FILE).json()
    retry(
        api,
        db,
        storage,
        monkeypatch,
        f"/api/v1/captures/{cid}/files/{file['id']}/complete",
        h,
        parts(file["storageKey"], file["uploadId"], b"abc"),
        after,
    )


@pytest.mark.parametrize("after", [True, False])
def test_segment(
    api: TestClient, db: Session, storage: S3Storage, monkeypatch: pytest.MonkeyPatch, after: bool
) -> None:
    from app.models import BundleSegment

    h = phone()
    segment_id = uuid4()
    url = f"/api/v1/captures/bundles/{scan(api, h)}/segments/{segment_id}"
    data = ustar(DEPTH[:1])
    api.put(
        url,
        headers=h,
        json={"members": [{"path": DEPTH[0], "bytes": len(DATA[DEPTH[0]])}], "bytes": len(data)},
    ).raise_for_status()
    row = db.get_one(BundleSegment, segment_id)
    assert row.upload_id
    retry(
        api,
        db,
        storage,
        monkeypatch,
        url + "/complete",
        h,
        parts(row.storage_key, row.upload_id, data),
        after,
    )


@pytest.mark.parametrize("after", [True, False])
def test_video(
    client: TestClient,
    db: Session,
    storage: S3Storage,
    monkeypatch: pytest.MonkeyPatch,
    after: bool,
) -> None:
    token = ask(client)
    start(client, token, 3)
    retry(
        client,
        db,
        storage,
        monkeypatch,
        URL + "/video/finish",
        {},
        {"token": token, "parts": deliver(db, storage, [b"abc"])},
        after,
    )


@pytest.mark.parametrize("after", [True, False])
def test_browser(
    api: TestClient, db: Session, storage: S3Storage, monkeypatch: pytest.MonkeyPatch, after: bool
) -> None:
    from collections.abc import Iterator

    from app.api.deps import _db
    from app.services import worker_wake
    from tests.test_guest_scans import DEVICE, begin, camera_path
    from tests.test_scan_lockdown import bearer

    def sessions() -> Iterator[Session]:
        with Session(db.get_bind(), expire_on_commit=False) as made:
            yield made

    api.app.dependency_overrides[_db] = sessions  # type: ignore[attr-defined]
    settings = state(api).settings
    monkeypatch.setattr(settings, "guest_scans", True)
    monkeypatch.setattr(settings, "browser_camera", "on")
    monkeypatch.setattr(worker_wake, "schedule", Mock())
    place, visitor, _ = begin(api)
    sensor = api.post(camera_path(place), headers=visitor, json=DEVICE).json()["sensorId"]
    recording = api.post(
        camera_path(place, f"/{sensor}/recordings"),
        headers=visitor,
        json={"startedAt": "2026-12-29T08:00:00Z", "durationS": 12},
    ).json()
    headers = bearer(recording["token"])
    root = f"/api/v1/captures/{recording['captureId']}/files"
    file = api.post(
        root,
        headers=headers,
        json={"filename": "recording.mp4", "contentType": "video/mp4", "bytes": 3},
    ).json()["file"]
    retry(
        api,
        db,
        storage,
        monkeypatch,
        f"{root}/{file['id']}/complete",
        headers,
        parts(file["storageKey"], file["uploadId"], b"abc"),
        after,
    )
