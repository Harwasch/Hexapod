"""The quick video sent with a scan request: a private link that opens one upload and no more."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.base import utcnow
from app.models.scan_request import ScanRequest
from app.schemas.scan_request import MAX_VIDEO_BYTES
from app.services import request_videos
from app.storage import S3Storage, get_storage
from tests.test_scan_requests import URL, WRITE, Clock, make_client

FORM = {"name": "Ada", "email": "ada@example.com", "notes": "Drone scan"}
AUTH = {"Authorization": f"Bearer {WRITE}"}
SIZE = request_videos.PART_BYTES + 5


@pytest.fixture
def client(db: Session, storage: S3Storage) -> Iterator[TestClient]:
    with make_client(db, Clock()) as test_client:
        app: Any = test_client.app
        app.dependency_overrides[get_storage] = lambda: storage
        yield test_client


def ask(client: TestClient, **more: str) -> str:
    answer = client.post(URL, json=FORM | more)
    assert answer.status_code == 202
    return str(answer.json()["video"])


def start(client: TestClient, token: str, size: int = SIZE) -> dict[str, Any]:
    answer = client.post(
        f"{URL}/video", json={"token": token, "type": "video/quicktime", "size": size}
    )
    assert answer.status_code == 200, answer.text
    return dict(answer.json())


def deliver(db: Session, storage: S3Storage, bodies: list[bytes]) -> list[str]:
    """What the phone does with the presigned addresses."""
    row = db.scalars(select(ScanRequest)).one()
    assert row.video_key and row.video_upload_id
    return [
        storage._client.upload_part(
            Bucket=storage.bucket,
            Key=row.video_key,
            UploadId=row.video_upload_id,
            PartNumber=number,
            Body=body,
        )["ETag"]
        for number, body in enumerate(bodies, 1)
    ]


def status(client: TestClient, token: str) -> Any:
    return client.post(f"{URL}/video/status", json={"token": token}).json()


def test_a_video_is_kept_with_its_request(
    client: TestClient, db: Session, storage: S3Storage
) -> None:
    token = ask(client)
    assert status(client, token) == {"received": False}
    upload = start(client, token)
    assert upload["size"] == request_videos.PART_BYTES
    assert [parse_qs(urlsplit(url).query)["partNumber"] for url in upload["urls"]] == [["1"], ["2"]]
    etags = deliver(db, storage, [b"a" * request_videos.PART_BYTES, b"b" * 5])
    listed = client.get(URL, headers=AUTH).json()[0]
    assert (listed["videoReceivedAt"], listed["videoUrl"]) == (None, None)

    done = client.post(f"{URL}/video/finish", json={"token": token, "parts": etags})
    assert done.json() == {"received": True}
    # A lost answer is asked for again, and says the same.
    again = client.post(f"{URL}/video/finish", json={"token": token, "parts": etags})
    assert again.json() == {"received": True}
    assert status(client, token) == {"received": True}
    listed = client.get(URL, headers=AUTH).json()[0]
    assert listed["videoReceivedAt"]
    assert f"/scan-requests/{listed['id']}/video.mov" in listed["videoUrl"]
    # One video a request: the link can't be used to replace it.
    assert client.post(f"{URL}/video", json={"token": token, "size": 5}).status_code == 409


def test_the_token_is_stored_only_as_a_hash(client: TestClient, db: Session) -> None:
    token = ask(client)
    row = db.scalars(select(ScanRequest)).one()
    assert len(token) >= 32
    assert token not in str(vars(row))
    assert token not in client.get(URL, headers=AUTH).text


def test_a_wrong_link_opens_nothing(client: TestClient) -> None:
    ask(client)
    dropped = ask(client, website="spam")  # answered like any other, and opens nothing
    for token in ("x" * 32, dropped):
        assert client.post(f"{URL}/video", json={"token": token, "size": 5}).status_code == 404
        assert client.post(f"{URL}/video/status", json={"token": token}).status_code == 404
        finish = {"token": token, "parts": ["x"]}
        assert client.post(f"{URL}/video/finish", json=finish).status_code == 404


def test_the_link_ends(client: TestClient, db: Session) -> None:
    token = ask(client)
    row = db.scalars(select(ScanRequest)).one()
    row.created_at = utcnow() - request_videos.LINK_LIFE - timedelta(minutes=1)
    db.commit()
    assert client.post(f"{URL}/video", json={"token": token, "size": 5}).status_code == 410


def test_a_video_too_large_is_refused(client: TestClient) -> None:
    token = ask(client)
    for size in (0, MAX_VIDEO_BYTES + 1):
        assert client.post(f"{URL}/video", json={"token": token, "size": size}).status_code == 422


def test_starting_again_drops_the_first_try(
    client: TestClient, db: Session, storage: S3Storage
) -> None:
    token = ask(client)
    start(client, token)
    row = db.scalars(select(ScanRequest)).one()
    assert row.video_key
    first = row.video_upload_id
    start(client, token, 3)
    db.refresh(row)
    assert row.video_upload_id != first
    left = storage._client.list_multipart_uploads(Bucket=storage.bucket).get("Uploads", [])
    assert [upload["UploadId"] for upload in left] == [row.video_upload_id]


def test_a_video_that_is_not_whole_is_not_kept(
    client: TestClient, db: Session, storage: S3Storage
) -> None:
    token = ask(client)
    start(client, token, 9)
    etags = deliver(db, storage, [b"short"])
    done = client.post(f"{URL}/video/finish", json={"token": token, "parts": etags})
    assert done.status_code == 422
    row = db.scalars(select(ScanRequest)).one()
    assert row.video_key and storage.head_object(row.video_key) is None
    assert status(client, token) == {"received": False}
    start(client, token, 9)  # and it can be sent again


def test_each_part_is_signed_for_its_own_length(client: TestClient) -> None:
    urls = start(client, ask(client))["urls"]
    for url in urls:
        assert "content-length" in parse_qs(urlsplit(url).query)["X-Amz-SignedHeaders"][0]
