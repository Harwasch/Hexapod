"""A visitor scans before signing up, sees only that scan, and signing up makes it theirs."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import Any
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.api import gate
from app.api.v1 import scenes
from app.config import get_settings
from app.models import Capture, CaptureFile, Job
from app.models.account import FOUNDER_ACCOUNT_ID, GUEST_ACCOUNT_ID, PlaceKey, UsageEvent
from app.models.base import utcnow
from app.models.enums import UploadStatus
from app.models.scene import Scene, SceneScan
from app.schemas.capture import CaptureFileComplete, CaptureFilePart
from app.services import browser_scan, captures, guest_scans, retention_schedule, worker_wake
from app.services.errors import InvalidInputError
from app.storage import S3Storage, get_storage
from tests.test_places import ROOT
from tests.test_places import rooms as rooms
from tests.test_scan_lockdown import OPERATOR, World, bearer, camera_path
from tests.test_scan_lockdown import buckets as buckets
from tests.test_scan_lockdown import locked as locked
from tests.test_scan_lockdown import world as world

GUESTS = "/api/v1/guest-scans"
DEVICE = {"device": "g" * 32}


@pytest.fixture(autouse=True)
def on(monkeypatch: pytest.MonkeyPatch) -> Mock:
    monkeypatch.setattr(get_settings(), "guest_scans", True)
    monkeypatch.setattr(get_settings(), "browser_camera", "on")
    wake = Mock()
    monkeypatch.setattr(worker_wake, "schedule", wake)
    return wake


def begin(client: TestClient) -> tuple[str, dict[str, str], str]:
    made = client.post(GUESTS)
    assert made.status_code == 201, made.text
    assert made.headers["cache-control"] == "no-store"
    body = made.json()
    return body["placeId"], bearer(body["key"]), body["key"]


def record(client: TestClient, db: Session, place: str, who: dict[str, str]) -> uuid.UUID:
    """One recording joined, uploaded and finished, short of real storage."""
    joined = client.post(camera_path(place), headers=who, json=DEVICE)
    assert joined.status_code == 201, joined.text
    made = client.post(
        camera_path(place, f"/{joined.json()['sensorId']}/recordings"),
        headers=who,
        json={"startedAt": "2026-12-29T08:00:00Z", "durationS": 12},
    )
    assert made.status_code == 201, made.text
    capture = uuid.UUID(made.json()["captureId"])
    file = {"filename": "recording.mp4", "contentType": "video/mp4", "bytes": 10}
    upload = client.post(
        f"/api/v1/captures/{capture}/files", headers=bearer(made.json()["token"]), json=file
    )
    assert upload.status_code == 201, upload.text
    return capture


def finish(db: Session, capture: uuid.UUID) -> None:
    db.execute(
        update(CaptureFile)
        .where(CaptureFile.capture_id == capture)
        .values(status=UploadStatus.COMPLETE)
    )
    db.commit()
    db.expire_all()
    browser_scan.recording_ready(db, get_settings(), capture, Mock())


@pytest.fixture
def stored(locked: TestClient, buckets: list[S3Storage]) -> TestClient:
    locked.app.dependency_overrides[get_storage] = lambda: buckets[0]  # type: ignore[attr-defined]
    return locked


def test_a_visitor_sees_and_records_their_own_place_and_nothing_else(
    stored: TestClient, db: Session, world: World
) -> None:
    place, guest, _ = begin(stored)
    other, stranger, _ = begin(stored)
    assert stored.get(f"{ROOT}/{place}/snapshot", headers=guest).status_code == 200
    for tail in (
        "",
        "/lod",
        "/history?at=2026-12-29T00:00:00Z",
        "/activity",
        "/elements",
        "/sensors",
    ):
        assert stored.get(f"{ROOT}/{place}{tail}", headers=guest).status_code == 200, tail
    viewer, worker = {"role": "viewer"}, {"role": "worker"}
    # 503: no live room in this test. The key itself was accepted.
    assert stored.post(f"{ROOT}/{place}/token", headers=guest, json=viewer).status_code in (
        200,
        503,
    )
    assert stored.post(f"{ROOT}/{place}/token", headers=guest, json=worker).status_code == 403
    record(stored, db, place, guest)

    for hidden in (other, world.place, world.founder_place):
        assert stored.get(f"{ROOT}/{hidden}/snapshot", headers=guest).status_code in (403, 404)
        assert stored.post(camera_path(hidden), headers=guest, json=DEVICE).status_code in (
            403,
            404,
        )
    assert stored.get(f"{ROOT}/{place}/snapshot", headers=stranger).status_code == 403
    # Nobody finds it in a list or by its id, and the key cannot list, change or delete.
    for who in (world.alice, OPERATOR):
        assert stored.get(f"{ROOT}/{place}/snapshot", headers=who).status_code == 404
        assert place not in stored.get(ROOT, headers=who).text
    assert stored.get(ROOT, headers=guest).status_code == 403
    assert stored.patch(f"{ROOT}/{place}", headers=guest, json={"name": "x"}).status_code == 403
    assert stored.delete(f"/api/v1/places/{place}", headers=guest).status_code == 403
    assert stored.post(f"{ROOT}/{place}/build", headers=guest, json={}).status_code == 403


def test_the_one_code_opens_the_page_or_the_app(
    stored: TestClient, db: Session, world: World
) -> None:
    place, guest, _ = begin(stored)
    link = stored.post(camera_path(place, "/link"), headers=guest)
    assert link.status_code == 201, link.text
    page, _, fragment = link.json()["url"].partition("#")
    named, key, code = fragment.split("/")
    assert page.endswith("/scan") and named == place
    assert link.json()["code"].replace("-", "") == code
    # In a browser: that phone scans, watches, and can sign up for it, but draws no more codes.
    phone = bearer(key)
    assert stored.get(f"{ROOT}/{place}/snapshot", headers=phone).status_code == 200
    assert stored.post(camera_path(place), headers=phone, json=DEVICE).status_code == 201
    assert stored.post(camera_path(place, "/link"), headers=phone).status_code == 403
    # In the app, signed in: redeeming the code makes the place theirs.
    redeemed = stored.post(
        "/api/v1/places/pairing/redeem",
        headers={**world.alice, "X-Hex-Phone-Instance": str(uuid.uuid4())},
        json={"code": code},
    )
    assert redeemed.status_code == 200, redeemed.text
    assert db.get_one(Scene, uuid.UUID(place)).owner_id == world.alice_id
    # The computer that drew the code still shows the scan; the browser key ended.
    assert stored.get(f"{ROOT}/{place}/snapshot", headers=guest).status_code == 200
    assert stored.get(f"{ROOT}/{place}/snapshot", headers=phone).status_code == 401


def test_the_live_services_find_a_visitors_scan_with_no_key_set_up(
    stored: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Live on 2026-12-29 the services signed in with the founder's token, which cannot see a
    visitor's place, so no builder ever joined and the quick 3D never came."""
    assert gate.live_service_key("t" * 40) == (
        "eed32cc8d3ee625f7195ee22fd5b39e662db049e501e3275acc5c99415b3f1ba"
    )  # .github/scripts/test_scene_room.py holds the same pair
    settings = get_settings()
    monkeypatch.setattr(settings, "api_service_keys", None)
    place, guest, _ = begin(stored)
    sensor = stored.post(camera_path(place), headers=guest, json=DEVICE).json()["sensorId"]
    present = [(uuid.UUID(place), uuid.UUID(sensor))]
    stored.app.dependency_overrides[scenes.room_sensors] = lambda: present  # type: ignore[attr-defined]
    assert settings.api_write_token
    live = bearer(gate.live_service_key(settings.api_write_token))
    assert stored.get(f"{ROOT}/active", headers=live).json() == [place]
    assert stored.get(f"{ROOT}/{place}/sensors/{sensor}", headers=live).status_code == 200
    assert stored.get(f"{ROOT}/active", headers=OPERATOR).json() == []
    assert stored.get("/api/v1/captures", headers=live).status_code == 403


def test_signing_up_makes_the_scan_theirs_and_starts_its_build_once(
    stored: TestClient, db: Session, world: World, on: Mock
) -> None:
    place, guest, key = begin(stored)
    capture = record(stored, db, place, guest)
    finish(db, capture)
    scan = db.scalars(select(SceneScan).where(SceneScan.capture_id == capture)).one()
    # Kept, but nothing is built for a visitor.
    assert scan.build_job_id is None
    assert db.scalar(select(Job.id).where(Job.capture_id == capture)) is None

    assert stored.post(GUESTS + "/claim", json={"key": key}).status_code == 401
    assert stored.post(GUESTS + "/claim", headers=guest, json={"key": key}).status_code == 403
    claimed = stored.post(GUESTS + "/claim", headers=world.alice, json={"key": key})
    assert claimed.status_code == 200 and claimed.json() == {"placeId": place}
    db.expire_all()
    assert db.get_one(Scene, uuid.UUID(place)).owner_id == world.alice_id
    assert db.get_one(Capture, capture).owner_id == world.alice_id
    job = db.scalars(select(Job).where(Job.capture_id == capture)).one()
    assert job.recipe == "browser-mesh" and db.get_one(SceneScan, scan.id).build_job_id == job.id
    assert stored.get(f"{ROOT}/{place}/snapshot", headers=world.alice).status_code == 200
    # The visitor's page goes on showing it for an hour, and can do nothing else any more.
    assert stored.get(f"{ROOT}/{place}/snapshot", headers=guest).status_code == 200
    assert stored.post(camera_path(place), headers=guest, json=DEVICE).status_code == 403
    assert stored.post(camera_path(place, "/link"), headers=guest).status_code == 403
    again = stored.post(GUESTS + "/claim", headers=world.bob, json={"key": key})
    assert again.status_code == 404
    row = db.scalars(select(PlaceKey).where(PlaceKey.scene_id == uuid.UUID(place))).one()
    assert row.expires_at <= utcnow() + guest_scans.WATCH_AFTER
    assert stored.get(f"{ROOT}/{place}/snapshot", headers=world.bob).status_code == 404


def test_signing_up_before_the_upload_ends_still_gets_the_build(
    stored: TestClient, db: Session, world: World
) -> None:
    place, guest, key = begin(stored)
    joined = stored.post(camera_path(place), headers=guest, json=DEVICE).json()
    made = stored.post(
        camera_path(place, f"/{joined['sensorId']}/recordings"),
        headers=guest,
        json={"startedAt": "2026-12-29T08:00:00Z", "durationS": 12},
    ).json()
    claimed = stored.post(GUESTS + "/claim", headers=world.alice, json={"key": key})
    assert claimed.status_code == 200
    # The upload carries on with its own token, though the capture has a new owner.
    file = {"filename": "recording.mp4", "contentType": "video/mp4", "bytes": 10}
    upload = stored.post(
        f"/api/v1/captures/{made['captureId']}/files", headers=bearer(made["token"]), json=file
    )
    assert upload.status_code == 201, upload.text
    capture = uuid.UUID(made["captureId"])
    finish(db, capture)
    assert db.scalar(select(Job.id).where(Job.capture_id == capture)) is not None


def test_a_customers_own_browser_recording_uploads(
    stored: TestClient, db: Session, world: World
) -> None:
    record(stored, db, world.place, world.alice)


def test_visitors_stop_at_the_days_limit_and_when_switched_off(
    stored: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "guest_scans_per_day", 1)
    first, one, _ = begin(stored)
    second, two, _ = begin(stored)
    assert stored.post(camera_path(first), headers=one, json=DEVICE).status_code == 201
    # The same scan joining again is not another one.
    assert stored.post(camera_path(first), headers=one, json=DEVICE).status_code == 201
    refused = stored.post(camera_path(second), headers=two, json=DEVICE)
    assert refused.status_code == 429 and "retry-after" in refused.headers
    assert stored.post(GUESTS).status_code == 429
    monkeypatch.setattr(settings, "guest_scans", False)
    assert stored.post(camera_path(first), headers=one, json=DEVICE).status_code == 404
    assert stored.post(GUESTS).status_code == 404
    used = select(UsageEvent).where(UsageEvent.owner_id == GUEST_ACCOUNT_ID)
    assert len(db.scalars(used).all()) == 1


def test_one_place_stores_only_so_much_until_it_is_saved(
    stored: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(guest_scans, "MAX_RECORDINGS", 2)
    monkeypatch.setattr(guest_scans, "MAX_FILES", 3)
    monkeypatch.setattr(guest_scans, "MAX_BYTES", 100)
    place, guest, _ = begin(stored)
    record(stored, db, place, guest)  # 10 bytes
    sensor = stored.post(camera_path(place), headers=guest, json=DEVICE).json()["sensorId"]

    def recording() -> Any:
        return stored.post(
            camera_path(place, f"/{sensor}/recordings"),
            headers=guest,
            json={"startedAt": "2026-12-29T09:00:00Z", "durationS": 12},
        )

    made = recording()
    assert made.status_code == 201
    assert recording().status_code == 409

    def add(size: int | None) -> int:
        return stored.post(
            f"/api/v1/captures/{made.json()['captureId']}/files",
            headers=bearer(made.json()["token"]),
            json={"filename": "recording.mp4", "contentType": "video/mp4", "bytes": size},
        ).status_code

    assert add(None) == 422
    # Both recordings share the place's room.
    assert add(91) == 409
    assert add(90) == 201
    assert add(1) == 409
    monkeypatch.setattr(guest_scans, "MAX_BYTES", 1000)
    assert add(1) == 201
    assert add(1) == 409  # the place's fourth file


def test_a_visitors_file_larger_than_promised_is_thrown_away(
    stored: TestClient, db: Session, buckets: list[S3Storage]
) -> None:
    place, guest, _ = begin(stored)
    capture = record(stored, db, place, guest)
    file = db.scalars(select(CaptureFile).where(CaptureFile.capture_id == capture)).one()
    assert file.upload_id is not None
    part = buckets[0]._client.upload_part(
        Bucket=buckets[0].bucket,
        Key=file.storage_key,
        UploadId=file.upload_id,
        PartNumber=1,
        Body=b"x" * 11,
    )
    with pytest.raises(InvalidInputError):
        captures.complete_file(
            db,
            buckets[0],
            capture,
            file.id,
            CaptureFileComplete(parts=[CaptureFilePart(part_number=1, etag=part["ETag"])]),
        )
    db.expire_all()
    assert file.status is UploadStatus.ABORTED
    assert buckets[0].head_object(file.storage_key) is None


def test_one_network_cannot_open_places_in_a_loop(stored: TestClient) -> None:
    answers = [stored.post(GUESTS).status_code for _ in range(6)]
    assert answers == [201] * 5 + [429]


def test_an_unclaimed_scan_is_erased_after_a_day_files_included(
    stored: TestClient, db: Session, world: World, buckets: list[S3Storage]
) -> None:
    def aged(make: Callable[[str, dict[str, str]], Any]) -> str:
        place, guest, _ = begin(stored)
        make(place, guest)
        db.execute(
            update(Scene)
            .where(Scene.id == uuid.UUID(place))
            .values(created_at=utcnow() - guest_scans.LIFETIME - timedelta(minutes=1))
        )
        db.commit()
        return place

    captures: list[uuid.UUID] = []
    # Finished, and given up halfway through the upload.
    done = aged(lambda p, g: captures.append(record(stored, db, p, g)))
    finish(db, captures[0])
    halfway = aged(lambda p, g: captures.append(record(stored, db, p, g)))
    fresh, _, _ = begin(stored)
    keys = list(
        db.scalars(select(CaptureFile.storage_key).where(CaptureFile.capture_id.in_(captures)))
    )
    for key in keys:
        buckets[0].put_object(key, b"video", content_type="video/mp4")
    counts = retention_schedule.sweep(db, buckets, write=True, keep_owner=FOUNDER_ACCOUNT_ID)
    assert counts is not None and counts["guestPlaces"] == 2
    db.expire_all()
    assert db.get(Scene, uuid.UUID(done)) is None and db.get(Scene, uuid.UUID(halfway)) is None
    assert all(db.get(Capture, c) is None for c in captures)
    assert len(keys) == 2 and all(buckets[0].head_object(key) is None for key in keys)
    assert db.get(Scene, uuid.UUID(fresh)) is not None
    assert db.get(Scene, uuid.UUID(world.place)) is not None


def test_a_visitor_follows_their_upload_and_it_ends_there_until_they_sign_up(
    stored: TestClient, db: Session
) -> None:
    place, guest, _ = begin(stored)
    capture = record(stored, db, place, guest)
    scan = stored.get(f"{ROOT}/{place}/snapshot", headers=guest).json()["scene"]["scanId"]
    url = f"{ROOT}/{place}/scans/{scan}/progress"
    assert stored.get(url, headers=guest).json()["step"] == "uploading"
    # The place's key is not the upload's.
    report = f"/api/v1/captures/{capture}/upload-progress"
    body = {"confirmedBytes": 5, "fraction": 0.5}
    assert stored.post(report, headers=guest, json=body).status_code == 403
    finish(db, capture)
    done = stored.get(url, headers=guest).json()
    assert (done["step"], done["fraction"], done["pace"]) == ("uploading", 1.0, None)
