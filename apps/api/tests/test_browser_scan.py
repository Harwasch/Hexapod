"""A browser recording that finished uploading becomes a scan and one 3D build."""

import json
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import Mock
from uuid import UUID, uuid5

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.scenes import append
from app.config import get_settings
from app.models import Capture, CaptureFile, Job
from app.models.account import Account
from app.models.base import utcnow
from app.models.enums import CaptureKind, UploadStatus
from app.models.scene import Scene, SceneScan, Sensor
from app.schemas import scene as s
from app.services import browser_scan, worker_wake
from app.services.errors import InvalidInputError, NotFoundError
from app.services.scene_history import visible_elements
from app.worker import mesh_publish
from tests.worker_stages import tiny_glb

STARTED = datetime(2026, 12, 27, 6, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def on(monkeypatch: pytest.MonkeyPatch) -> Mock:
    wake = Mock()
    monkeypatch.setattr(worker_wake, "schedule", wake)
    monkeypatch.setattr(get_settings(), "browser_camera", "on")
    return wake


def camera(db: Session) -> tuple[Scene, Sensor]:
    place = Scene(name="Simulated")
    db.add(place)
    db.flush()
    sensor = Sensor(scene_id=place.id, name="Phone browser", kind="browser", simulated=False)
    db.add(sensor)
    db.flush()
    return place, sensor


def recording(
    db: Session, place: Scene, sensor: Sensor, start: datetime = STARTED, **metadata: Any
) -> tuple[Capture, CaptureFile]:
    capture = Capture(
        slug="browser-" + secrets.token_hex(4),
        name="Browser camera",
        kind=CaptureKind.VIDEO,
        captured_at=start,
        metadata_={
            "origin": "browser-camera",
            "sceneId": str(place.id),
            "sensorId": str(sensor.id),
            "durationS": 60.0,
            **metadata,
        },
    )
    db.add(capture)
    db.flush()
    file = CaptureFile(
        capture_id=capture.id,
        filename="recording.webm",
        content_type="video/webm",
        storage_key="captures/" + secrets.token_hex(8),
        status=UploadStatus.COMPLETE,
        bytes=9,
    )
    db.add(file)
    db.commit()
    db.refresh(capture)
    return capture, file


def keyframe(db: Session, place: Scene, sensor: Sensor, seconds: float, x: float) -> None:
    ms = round((STARTED + timedelta(seconds=seconds)).timestamp() * 1000)
    element = s.ElementCreate(
        id=f"kf:{sensor.id}:{ms}",
        class_name="keyframe",
        layer="photo",
        pose=[x, 1.5, 0, 0, 0, 0, 1],
        bounds=[0, 0, 0, 1, 1, 1],
        provenance="inferred",
        evidence_refs=[str(sensor.id), "estimated:true"],
        device_ms=ms,
    )
    append(db, place, s.RevisionCreate(op="upsert", element=element, expected_version=0), utcnow())


def ready(db: Session, capture: Capture) -> SceneScan | None:
    return browser_scan.recording_ready(db, get_settings(), capture.id, Mock())


def test_a_recording_becomes_a_scan_with_one_build_that_knows_its_track(
    db: Session, on: Mock
) -> None:
    place, sensor = camera(db)
    other = Sensor(scene_id=place.id, name="Other", kind="browser", simulated=False)
    db.add(other)
    db.flush()
    keyframe(db, place, sensor, -5, 9)  # before this recording
    for i in range(3):
        keyframe(db, place, sensor, 1 + i, i)
    keyframe(db, place, other, 2, 50)
    capture, _ = recording(db, place, sensor)
    scan = ready(db, capture)
    assert scan is not None and on.call_count == 1
    assert (scan.scene_id, scan.sensor_id, scan.capture_id) == (place.id, sensor.id, capture.id)
    assert scan.stopped_at == STARTED + timedelta(seconds=60)
    assert scan.quality == "auto" and scan.placement == "locked"
    job = db.scalars(select(Job)).one()
    assert job.recipe == "browser-mesh" and job.id == scan.build_job_id
    assert job.id == uuid5(capture.id, "browser-mesh")
    track = job.params["pose"]["track"]
    assert [row["t"] for row in track] == [1, 2, 3]
    assert [row["c2w"][3] for row in track] == [0, 1, 2] and len(track[0]["c2w"]) == 16
    # A repeated completion changes nothing.
    assert ready(db, capture) is None
    assert len(db.scalars(select(Job)).all()) == 1


def test_a_second_recording_by_the_same_browser_keeps_the_first(db: Session) -> None:
    place, sensor = camera(db)
    first = ready(db, recording(db, place, sensor)[0])
    second = ready(db, recording(db, place, sensor, STARTED + timedelta(minutes=5))[0])
    assert first and second and first.sensor_id == sensor.id != second.sensor_id
    assert second.placement == "approximate" and second.uncertainty_m
    extra = db.get(Sensor, second.sensor_id)
    # It never answers a rejoin: the browser is still its first sensor.
    assert extra and extra.kind == "browser" and extra.device_hash is None


def test_nothing_starts_before_every_file_is_stored_or_while_switched_off(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    place, sensor = camera(db)
    capture, file = recording(db, place, sensor)
    file.status = UploadStatus.IN_PROGRESS
    db.commit()
    assert ready(db, capture) is None
    file.status, file.filename = UploadStatus.COMPLETE, "seed-poses.json"
    db.commit()
    assert ready(db, capture) is None
    file.filename = "recording.mp4"
    db.commit()
    monkeypatch.setattr(get_settings(), "browser_camera", "off")
    assert ready(db, capture) is None
    assert db.scalars(select(Job)).all() == [] and db.scalars(select(SceneScan)).all() == []


def test_a_recording_cannot_name_another_places_camera(db: Session) -> None:
    place, _ = camera(db)
    _, stranger = camera(db)
    capture, _ = recording(db, place, stranger)
    with pytest.raises(NotFoundError):
        ready(db, capture)
    broken, _ = recording(db, place, stranger, sensorId="nope")
    with pytest.raises(InvalidInputError):
        ready(db, broken)


def test_a_recording_cannot_join_another_owners_place(db: Session) -> None:
    place, sensor = camera(db)
    customer = Account(principal_id="camera-customer")
    db.add(customer)
    db.flush()
    capture, _ = recording(db, place, sensor)
    capture.owner_id = customer.id
    db.commit()
    with pytest.raises(NotFoundError):
        ready(db, capture)
    assert db.scalars(select(Job)).all() == [] and db.scalars(select(SceneScan)).all() == []


def test_completing_the_upload_starts_the_build_and_never_fails_it(
    client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services import captures

    place, sensor = camera(db)
    capture, file = recording(db, place, sensor)
    monkeypatch.setattr(captures, "complete_file", lambda *_: file)
    url = f"/api/v1/captures/{capture.id}/files/{file.id}/complete"
    done = client.post(url, json={"parts": [{"partNumber": 1, "etag": "x"}]})
    assert done.status_code == 200, done.text
    assert db.scalars(select(Job)).one().recipe == "browser-mesh"

    broken, stored = recording(db, place, sensor, sensorId="nope")
    monkeypatch.setattr(captures, "complete_file", lambda *_: stored)
    url = f"/api/v1/captures/{broken.id}/files/{stored.id}/complete"
    assert client.post(url, json={"parts": [{"partNumber": 1, "etag": "x"}]}).status_code == 200


def test_the_finished_mesh_is_published_into_the_place(db: Session, tmp_path: Path) -> None:
    place, sensor = camera(db)
    capture, _ = recording(db, place, sensor)
    scan = ready(db, capture)
    assert scan and scan.build_job_id
    (tmp_path / "lod0.glb").write_bytes(tiny_glb(1))
    level = {"lod": 0, "file": "lod0.glb", "triangles": 1, "bounds": [0, 0, 0, 1, 1, 1]}
    (tmp_path / "real.json").write_text(json.dumps({"schema": "mesh-lods/1", "lods": [level]}))
    summary = mesh_publish.publish(db, capture.id, scan.build_job_id, tmp_path)
    assert summary["levels"] == [f"real:{sensor.id}:lod0"]
    now = utcnow()
    shown = visible_elements(db, UUID(str(place.id)), now, now, layer="real")
    assert [e.id for e in shown] == summary["levels"] and shown[0].url


def started(db: Session, capture: Capture) -> SceneScan | None:
    return browser_scan.recording_started(db, get_settings(), capture.id)


def uploading(db: Session, place: Scene, sensor: Sensor) -> tuple[Capture, CaptureFile, SceneScan]:
    capture, file = recording(db, place, sensor)
    file.status, file.bytes = UploadStatus.IN_PROGRESS, 1000
    db.commit()
    scan = started(db, capture)
    assert scan is not None
    return capture, file, scan


def test_the_place_shows_a_recording_while_it_uploads(client: TestClient, db: Session) -> None:
    place, sensor = camera(db)
    capture, file, scan = uploading(db, place, sensor)
    # A small file beside it is not what is waited for.
    db.add(
        CaptureFile(
            capture_id=capture.id,
            filename="seed-poses.json",
            content_type="application/json",
            storage_key="captures/seed",
            status=UploadStatus.COMPLETE,
            bytes=5,
        )
    )
    db.commit()
    root = f"/api/v1/scenes/{place.id}"
    listed = next(p for p in client.get("/api/v1/scenes").json() if p["id"] == str(place.id))
    assert listed["scanId"] == str(scan.id) and listed["stoppedAt"]
    report = f"/api/v1/captures/{capture.id}/upload-progress"
    for stored in (420, 100):  # the second arrives late
        body = {"confirmedBytes": stored, "bytesPerSecond": 50, "fraction": stored / 1000}
        assert client.post(report, json=body).status_code == 204
    db.expire_all()
    shown = client.get(f"{root}/scans/{scan.id}/progress").json()
    assert (shown["step"], shown["fraction"]) == ("uploading", 0.42)
    assert (shown["confirmedBytes"], shown["totalBytes"], shown["bytesPerSecond"]) == (
        420,
        1000,
        50,
    )
    # The same scan goes on to its build.
    file.status = UploadStatus.COMPLETE
    db.commit()
    done = ready(db, capture)
    assert done is not None and done.id == scan.id
    assert (done.result, done.sensor_id, done.quality) == ("new", sensor.id, "auto")
    assert client.get(f"{root}/scans/{scan.id}/progress").json()["step"] == "aligning"


def test_an_upload_tried_again_is_the_same_scan(db: Session) -> None:
    place, sensor = camera(db)
    _, _, scan = uploading(db, place, sensor)
    scan.upload_confirmed_bytes, scan.upload_fraction = 900, 0.9
    db.commit()
    again, _, same = uploading(db, place, sensor)
    assert same.id == scan.id and same.capture_id == again.id
    assert same.upload_confirmed_bytes is None and same.upload_fraction is None
    assert started(db, again) is None  # its second file
    assert len(db.scalars(select(SceneScan)).all()) == 1


def test_an_unfinished_upload_builds_nothing_and_ends_when_its_page_is_gone(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services import scan_progress

    place, sensor = camera(db)
    capture, file, scan = uploading(db, place, sensor)
    assert scan_progress.progress(db, scan).step == "uploading"
    monkeypatch.setattr(scan_progress, "utcnow", lambda: utcnow() + timedelta(minutes=6))
    gone = scan_progress.progress(db, scan)
    assert (gone.step, gone.failed_step) == ("failed", "uploading")
    # The next scan is still the place's first.
    second = ready(db, recording(db, place, sensor, STARTED + timedelta(minutes=5))[0])
    assert second is not None and second.placement == "locked" and second.result == "new"
    # Deleted while it uploaded: it stays deleted.
    scan.deleted_at, file.status = utcnow(), UploadStatus.COMPLETE
    db.commit()
    assert ready(db, capture) is None and scan.build_job_id is None
