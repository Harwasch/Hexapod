"""A completed phone upload stores bytes; only an explicit action buys training."""

import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import boto3
import pytest
from fastapi import BackgroundTasks, Request
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import _db
from app.api.v1 import captures as capture_routes
from app.api.v1 import phone as phone_routes
from app.config import Settings
from app.main import create_app
from app.models import Capture, CaptureFile, Job
from app.models.enums import RunStatus
from app.schemas.capture import CaptureFileComplete
from app.schemas.job import JobCreate
from app.services import capture_bundles, captures, jobs, phone_access, recipes, worker_wake
from app.services.errors import ConflictError
from app.storage import S3Storage, get_storage
from app.worker.claim import anything_claimable
from app.worker.config import WorkerConfig
from app.worker.loop import Worker
from tests.conftest import WORKER_BUCKET
from tests.test_phone_app_access import ADMIN, PHONE, settings


@pytest.fixture
def app_client(db: Session, storage: S3Storage) -> Iterator[TestClient]:
    app = create_app(settings(phone_upload_auto_process=False))
    app.dependency_overrides[_db] = lambda: db
    app.dependency_overrides[get_storage] = lambda: storage
    with TestClient(app) as client:
        yield client


def upload(client: TestClient, scan: uuid.UUID | None = None) -> str:
    capture = client.put(
        f"/api/v1/captures/bundles/{scan or uuid.uuid4()}",
        headers=PHONE,
        json={"name": "Stored phone scan", "kind": "video"},
    ).json()
    base = f"/api/v1/captures/{capture['id']}"
    file = client.put(
        base + "/bundle-upload",
        headers=PHONE,
        json={"filename": "capture.hexcap", "contentType": "application/x-hex-capture", "bytes": 3},
    ).json()
    etag = boto3.client("s3", region_name="us-east-1").upload_part(
        Bucket=WORKER_BUCKET,
        Key=file["storageKey"],
        UploadId=file["uploadId"],
        PartNumber=1,
        Body=b"abc",
    )["ETag"]
    response = client.post(
        base + f"/files/{file['id']}/complete",
        headers=PHONE,
        json={"parts": [{"partNumber": 1, "etag": etag}]},
    )
    assert response.status_code == 200, response.text
    return str(capture["id"])


def test_upload_auto_process_defaults_off() -> None:
    assert (
        Settings(_env_file=None, phone_upload_auto_process=False).phone_upload_auto_process is False
    )
    assert Settings.model_fields["phone_upload_auto_process"].default is False


@pytest.mark.parametrize("automatic", [False, True])
def test_phone_upload_waits_for_refine_and_double_press_recovers_job(
    app_client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch, automatic: bool
) -> None:
    app_client.app.state.settings.phone_upload_auto_process = automatic  # type: ignore[attr-defined]
    wake = Mock()
    monkeypatch.setattr(worker_wake, "schedule", wake)
    cid = upload(app_client)
    detail = app_client.get(f"/api/v1/captures/{cid}", headers=PHONE).json()
    assert detail["status"] == "not-started"  # Existing stored/unprocessed state.
    assert len(detail["jobs"]) == 0
    assert db.scalar(select(func.count()).select_from(Job)) == 0
    assert wake.call_count == 0

    url = f"/api/v1/captures/{cid}/process-bundle"
    first = app_client.post(url, headers=PHONE)
    assert first.status_code == 202, first.text
    expected = uuid.uuid5(uuid.UUID(cid), "photo-reconstruct")
    assert first.json()["id"] == str(expected)
    second = app_client.post(url, headers=PHONE)
    assert second.status_code == 202, second.text
    assert second.json()["id"] == first.json()["id"]
    card = app_client.post(
        f"/api/v1/captures/{cid}/process", headers=ADMIN, json={"recipe": "photo-reconstruct"}
    )
    assert card.status_code == 409, card.text
    assert db.scalar(select(func.count()).select_from(Job)) == 1


@pytest.mark.parametrize("automatic", [False, True])
@pytest.mark.parametrize("origin", ["phone-key", "desktop"])
def test_upload_completion_never_dispatches_without_build(
    monkeypatch: pytest.MonkeyPatch, automatic: bool, origin: str
) -> None:
    capture = Capture(
        id=uuid.uuid4(), metadata_={"origin": origin, "bundleFormat": "hex-capture-v1"}
    )
    file = CaptureFile(capture=capture)
    monkeypatch.setattr(captures, "complete_file", Mock(return_value=file))
    read = Mock()
    monkeypatch.setattr(captures, "file_to_read", Mock(return_value=read))
    process = Mock()
    wake = Mock()
    monkeypatch.setattr(capture_bundles, "process", process)
    monkeypatch.setattr(phone_access, "check_run", Mock())
    monkeypatch.setattr(worker_wake, "schedule", wake)
    settings_value = Settings(_env_file=None, phone_upload_auto_process=automatic)
    result = capture_routes.complete_file(
        capture.id,
        uuid.uuid4(),
        CaptureFileComplete(parts=[{"partNumber": 1, "etag": "x"}]),
        Mock(spec=Session),
        Mock(),
        settings_value,
        BackgroundTasks(),
    )
    assert result is read
    assert process.call_count == wake.call_count == 0


def test_on_demand_locks_before_creating_and_preserves_legacy_job_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = Mock(spec=Session)
    cid = uuid.uuid4()
    monkeypatch.setattr(jobs, "get_capture", Mock())
    new = Job(id=uuid.uuid5(cid, "photo-reconstruct"))
    create = Mock(return_value=new)
    monkeypatch.setattr(jobs, "create_job", create)
    db.scalar.return_value = None
    payload = JobCreate(recipe="photo-reconstruct")
    assert jobs.create_on_demand(db, cid, payload) is new
    assert "FOR UPDATE" in str(db.scalar.call_args_list[0].args[0])
    assert create.call_args.kwargs["job_id"] == new.id
    for status in (RunStatus.NOT_STARTED, RunStatus.IN_PROGRESS, RunStatus.COMPLETE):
        old = Job(id=uuid.uuid4(), status=status)
        db.scalar.side_effect = [None, old]
        assert jobs.create_on_demand(db, cid, payload) is old
    create.assert_called_once()


def test_stopped_unclaimed_phone_job_restarts_with_same_id(monkeypatch: pytest.MonkeyPatch) -> None:
    db = Mock(spec=Session)
    cid = uuid.uuid4()
    job = Job(id=uuid.uuid4(), status=RunStatus.CANCELLED, steps=[], error="Stopped")
    db.scalar.side_effect = [None, job]
    monkeypatch.setattr(jobs, "get_capture", Mock())
    monkeypatch.setattr(recipes, "check_overrides", Mock())
    create = Mock()
    monkeypatch.setattr(jobs, "create_job", create)
    assert (
        jobs.create_on_demand(db, cid, JobCreate(recipe="photo-reconstruct"), retry_failed=True)
        is job
    )
    assert job.status == RunStatus.NOT_STARTED and job.error is None
    create.assert_not_called()
    db.commit.assert_called_once()


def test_legacy_phone_process_is_idempotent(app_client: TestClient, db: Session) -> None:
    from tests.test_phone import uploaded

    cid = app_client.post("/api/v1/phone/captures", headers=PHONE, json={}).json()["capture"]["id"]
    uploaded(db, cid)
    db.commit()
    url = f"/api/v1/phone/captures/{cid}/process"
    first = app_client.post(url, headers=PHONE, json={"recipe": "photo-reconstruct"})
    second = app_client.post(url, headers=PHONE, json={"recipe": "photo-reconstruct"})
    assert first.status_code == second.status_code == 202
    assert (
        first.json()["id"]
        == second.json()["id"]
        == str(uuid.uuid5(uuid.UUID(cid), "photo-reconstruct"))
    )
    assert db.scalar(select(func.count()).select_from(Job)) == 1


@pytest.mark.parametrize("bundle", [False, True])
def test_admin_process_preserves_new_run_options(
    monkeypatch: pytest.MonkeyPatch, bundle: bool
) -> None:
    db = Mock(spec=Session)
    cid = uuid.uuid4()
    metadata = {"origin": "phone-key"}
    if bundle:
        metadata["bundleFormat"] = "hex-capture-v1"
    monkeypatch.setattr(captures, "get_capture", Mock(return_value=Capture(metadata_=metadata)))
    create = Mock(return_value=Job())
    monkeypatch.setattr(jobs, "create_job", create)
    monkeypatch.setattr(capture_bundles, "process", Mock(return_value=Job()))
    monkeypatch.setattr(jobs, "create_on_demand", Mock(return_value=Job()))
    monkeypatch.setattr(jobs, "job_to_read", Mock())
    monkeypatch.setattr(worker_wake, "schedule", Mock())
    payload = JobCreate(
        recipe="photo-reconstruct",
        params={"train": {"schedule_scale": 0.5}},
        provider="modal",
        tier="l4",
    )
    capture_routes.process_capture(cid, payload, db, BackgroundTasks())
    create.assert_called_once_with(db, cid, payload)


@pytest.mark.parametrize("bundle", [False, True])
def test_admin_new_run_after_finished_phone_job_keeps_overrides(
    app_client: TestClient, db: Session, bundle: bool
) -> None:
    from tests.test_phone import uploaded

    if bundle:
        cid = upload(app_client)
    else:
        cid = app_client.post("/api/v1/phone/captures", headers=PHONE, json={}).json()["capture"][
            "id"
        ]
        uploaded(db, cid)
        db.commit()
    url = f"/api/v1/captures/{cid}/process"
    first = app_client.post(url, headers=ADMIN, json={"recipe": "photo-reconstruct"})
    assert first.status_code == 202, first.text
    job = db.get(Job, uuid.UUID(first.json()["id"]))
    assert job is not None
    job.status = RunStatus.COMPLETE
    db.commit()
    payload = {
        "recipe": "photo-reconstruct",
        "params": {"train": {"schedule_scale": 0.5}},
        "provider": "modal",
        "tier": "l4",
    }
    second = app_client.post(url, headers=ADMIN, json=payload)
    assert second.status_code == 202, second.text
    assert second.json()["id"] != first.json()["id"]
    for key, value in payload.items():
        assert second.json()[key] == value
    assert db.scalar(select(func.count()).select_from(Job)) == 2


@pytest.mark.parametrize("status", [RunStatus.ERROR, RunStatus.CANCELLED])
def test_phone_bundle_refine_requeues_dead_job_in_place(
    app_client: TestClient, db: Session, status: RunStatus
) -> None:
    cid = upload(app_client)
    url = f"/api/v1/captures/{cid}/process-bundle"
    first = app_client.post(url, headers=PHONE)
    assert first.status_code == 202, first.text
    job = db.get(Job, uuid.UUID(first.json()["id"]))
    assert job is not None
    job.status = status
    db.commit()
    retried = app_client.post(url, headers=PHONE)
    assert retried.status_code == 202, retried.text
    assert retried.json()["id"] == first.json()["id"]
    assert retried.json()["status"] == "not-started"
    assert db.scalar(select(func.count()).select_from(Job)) == 1


def request_for_refine(credential: str, header: str | None) -> Request:
    headers = [] if header is None else [(b"x-hex-refine", header.encode())]
    request = Request({"type": "http", "headers": headers})
    request.state.api_credential = credential
    return request


@pytest.mark.parametrize("credential", ["phone", "write"])
@pytest.mark.parametrize("automatic", [False, True])
@pytest.mark.parametrize("header", [None, "0", "1"])
def test_cloud_refine_gate_distinguishes_phone_and_admin(
    monkeypatch: pytest.MonkeyPatch, credential: str, automatic: bool, header: str | None
) -> None:
    process = Mock(return_value=Job())
    monkeypatch.setattr(capture_bundles, "process", process)
    monkeypatch.setattr(captures, "get_capture", Mock())
    monkeypatch.setattr(phone_access, "check_run", Mock())
    monkeypatch.setattr(jobs, "job_to_read", Mock())
    monkeypatch.setattr(worker_wake, "schedule", Mock())
    args = (
        uuid.uuid4(),
        Mock(spec=Session),
        BackgroundTasks(),
        request_for_refine(credential, header),
        Settings(_env_file=None, phone_upload_auto_process=automatic),
    )
    if credential == "phone" and header != "1":
        with pytest.raises(ConflictError, match="Update the app to refine in the cloud"):
            capture_routes.process_bundle(*args)
        process.assert_not_called()
    else:
        capture_routes.process_bundle(*args)
        assert process.call_args.kwargs["phone"] == (credential == "phone")


@pytest.mark.parametrize("header", [None, "1"])
def test_legacy_phone_process_requires_explicit_refine(
    monkeypatch: pytest.MonkeyPatch, header: str | None
) -> None:
    create = Mock(return_value=Job())
    monkeypatch.setattr(jobs, "create_on_demand", create)
    monkeypatch.setattr(jobs, "job_to_read", Mock())
    monkeypatch.setattr(
        captures, "get_capture", Mock(return_value=Capture(metadata_={"origin": "phone-key"}))
    )
    monkeypatch.setattr(phone_access, "check_run", Mock())
    monkeypatch.setattr(worker_wake, "schedule", Mock())
    args = (
        uuid.uuid4(),
        JobCreate(recipe="photo-reconstruct"),
        Mock(spec=Session),
        BackgroundTasks(),
        request_for_refine("phone", header),
        Settings(_env_file=None, phone_upload_auto_process=False),
    )
    if header is None:
        with pytest.raises(ConflictError, match="Update the app to refine in the cloud"):
            phone_routes.process_phone_capture(*args)
        create.assert_not_called()
    else:
        phone_routes.process_phone_capture(*args)
        create.assert_called_once()


@pytest.mark.parametrize("bundle", [False, True])
def test_phone_gate_blocks_legacy_automatic_requests(
    app_client: TestClient, db: Session, bundle: bool
) -> None:
    from tests.test_phone import uploaded

    if bundle:
        cid = upload(app_client)
        url = f"/api/v1/captures/{cid}/process-bundle"
        payload = {}
    else:
        cid = app_client.post("/api/v1/phone/captures", headers=PHONE, json={}).json()["capture"][
            "id"
        ]
        uploaded(db, cid)
        db.commit()
        url = f"/api/v1/phone/captures/{cid}/process"
        payload = {"recipe": "photo-reconstruct"}
    old_headers = {key: value for key, value in PHONE.items() if key != "X-Hex-Refine"}
    refused = app_client.post(url, headers=old_headers, json=payload)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == "Update the app to refine in the cloud"
    assert db.scalar(select(func.count()).select_from(Job)) == 0
    accepted = app_client.post(url, headers={**PHONE, "X-Hex-Refine": "1"}, json=payload)
    assert accepted.status_code == 202, accepted.text
    assert db.scalar(select(func.count()).select_from(Job)) == 1


@pytest.mark.parametrize(
    "quality,before", [("fast", True), ("fast", False), ("high", False), ("max", True)]
)
def test_scan_build(app_client: TestClient, db: Session, quality: str, before: bool) -> None:
    import secrets

    config = app_client.app.state.settings  # type: ignore[attr-defined]
    config.livekit_api_key = secrets.token_hex(10)
    config.livekit_api_secret = secrets.token_hex(32)
    config.livekit_url = "ws://localhost"
    scan = uuid.uuid4()
    root = "/api/v1/scenes"
    grant = app_client.post(
        root + "/phone", headers=PHONE, json={"name": "Room", "scanId": str(scan)}
    )
    path = root + "/" + grant.json()["sceneId"]
    data = {"quality": quality, "keepImproving": True}
    url = path + "/build"
    assert app_client.post(url, headers=PHONE, json=data).status_code == 409
    stop = f"{root}/phone/{scan}/stop"
    stopped = app_client.post(stop, headers=PHONE).json()
    assert stopped["stoppedAt"] and stopped["quality"] is None
    assert app_client.post(stop, headers=PHONE).json() == stopped
    if before:
        assert app_client.post(url, headers=PHONE, json=data).status_code == 200
    assert not db.scalar(select(Job))
    cid = upload(app_client, scan)
    if not before:
        assert not db.scalar(select(Job))
    result = app_client.post(url, headers=ADMIN, json=data)
    assert result.status_code == 200, result.text
    assert result.json()["keepImproving"] and result.json()["captureId"] == cid
    assert app_client.post(url, headers=PHONE, json=data).json() == result.json()
    if quality == "fast":
        # Fast buys only the CPU full-resolution pass, even with Keep improving on, and
        # it is not the scan's GPU build.
        job = db.scalars(select(Job)).one()
        assert job.recipe == "photo-fullres" and job.recipe_version == "1"
        assert job.id == uuid.uuid5(uuid.UUID(cid), "photo-fullres")
        assert result.json()["buildJobId"] is None
    else:
        assert (
            app_client.post(
                url, headers=ADMIN, json={**data, "quality": "max" if quality != "max" else "fast"}
            ).status_code
            == 409
        )
        job = db.scalars(select(Job)).one()
        assert str(job.id) == result.json()["buildJobId"]
        assert job.recipe_version == "18"
        assert job.params["normalize"]["capture_bundle"]
        if quality == "max":
            assert job.params["train"]["budget_mode"] == "gpu-max"
            assert job.params["train"]["data_factor"] == 1
    foreign = app_client.post(
        root, headers=ADMIN, json={"name": "Other", "scanId": str(uuid.uuid4())}
    ).json()
    assert (
        app_client.post(root + "/" + foreign["id"] + "/build", headers=PHONE, json=data).status_code
        == 401
    )


def test_phone_room_resume_at_budget_and_ownership(app_client: TestClient) -> None:
    import secrets

    config = app_client.app.state.settings  # type: ignore[attr-defined]
    config.livekit_api_key = secrets.token_hex(10)
    config.livekit_api_secret = secrets.token_hex(32)
    config.livekit_url = "ws://localhost"
    config.api_phone_daily_captures = 1
    root = "/api/v1/scenes"
    scan = uuid.uuid4()
    data = {"name": "Room", "scanId": str(scan)}
    start = root + "/phone"
    first = app_client.post(start, headers=PHONE, json=data)
    assert first.status_code == 201
    again = app_client.post(start, headers=PHONE, json=data)
    assert again.status_code == 201
    assert again.json()["identity"] == first.json()["identity"]
    assert again.json()["sceneId"] == first.json()["sceneId"]
    assert bool(again.json()["token"] != first.json()["token"])
    another = {"name": "Other", "scanId": str(uuid.uuid4())}
    assert app_client.post(start, headers=PHONE, json=another).status_code == 409
    roster = root + "/" + first.json()["sceneId"] + "/sensors"
    assert len(app_client.get(roster, headers=ADMIN).json()) == 1
    # A room must not consume its own archive's last slot.
    upload(app_client, scan)
    assert app_client.post(start, headers=PHONE, json=data).status_code == 201
    assert app_client.post(start, headers=PHONE, json=another).status_code == 409
    assert app_client.post(start, headers=ADMIN, json=another).status_code == 201
    assert app_client.post(start, headers=PHONE, json=another).status_code == 401
    sid = first.json()["identity"].split(":")[1]
    assert app_client.delete(roster + "/" + sid, headers=ADMIN).status_code == 204
    assert app_client.post(start, headers=PHONE, json=data).status_code == 409


def test_phone_room_creation_respects_existing_capture_budget(app_client: TestClient) -> None:
    import secrets

    config = app_client.app.state.settings  # type: ignore[attr-defined]
    config.livekit_api_key = secrets.token_hex(10)
    config.livekit_api_secret = secrets.token_hex(32)
    config.livekit_url = "ws://localhost"
    config.api_phone_daily_captures = 1
    upload(app_client)
    payload = {"name": "Room", "scanId": str(uuid.uuid4())}
    assert app_client.post("/api/v1/scenes/phone", headers=PHONE, json=payload).status_code == 409


@pytest.mark.parametrize("tier", ["high", "max"])
def test_upgrade_preserves_fast_until_the_exact_job_completes(
    app_client: TestClient, db: Session, tier: str
) -> None:
    from app.models.base import utcnow
    from app.models.scene import Scene, SceneScan

    place = Scene(name="Archive", phone_owned=True)
    db.add(place)
    db.flush()
    scan = SceneScan(scene_id=place.id, quality="fast", stopped_at=utcnow())
    db.add(scan)
    db.commit()
    path = f"/api/v1/scenes/{place.id}"
    payload = {"quality": tier, "keepImproving": False, "scanId": str(scan.id)}

    def request() -> Any:
        return app_client.post(path + "/build", headers=ADMIN, json=payload)

    assert request().status_code == 409
    assert db.scalar(select(Job)) is None
    cid = upload(app_client, scan.id)
    previous = Job(
        capture_id=uuid.UUID(cid),
        recipe="photo-reconstruct",
        recipe_version="18",
        status=RunStatus.COMPLETE,
    )
    db.add(previous)
    db.flush()
    scan.build_job_id = previous.id
    db.commit()
    for _ in range(2):
        response = request()
        assert response.status_code == 200, response.text
        head = response.json()
        assert head["quality"] == "fast" and head["buildJobId"] == str(previous.id)
        assert head["upgradeQuality"] == tier
    assert (
        app_client.post(
            path + "/build",
            headers=ADMIN,
            json={**payload, "quality": "max" if tier == "high" else "high"},
        ).status_code
        == 409
    )
    job = db.scalars(select(Job).where(Job.id != previous.id)).one()
    assert job.capture_id == previous.capture_id
    assert job.params == recipes.scan_params(tier)
    job.status = RunStatus.ERROR
    db.commit()
    current = app_client.get(path, headers=ADMIN).json()
    assert (
        current["buildJobId"] == str(previous.id)
        and current["quality"] == "fast"
        and current["upgradeQuality"] is None
    )
    assert request().status_code == 200
    retry = db.scalars(select(Job).where(Job.status == RunStatus.NOT_STARTED)).one()
    assert retry.id != job.id
    job.status = RunStatus.COMPLETE
    db.commit()
    db.expire_all()
    assert app_client.get(path, headers=ADMIN).json()["quality"] == "fast"
    retry.status = RunStatus.COMPLETE
    db.commit()
    db.expire_all()
    result = app_client.get(path + "/snapshot", headers=ADMIN).json()["scene"]
    assert result["quality"] == tier and result["buildJobId"] == str(retry.id)
    assert result["upgradeQuality"] is None
    assert db.get(Job, previous.id) is not None


@pytest.mark.parametrize(
    "tier,outcome,late_callback",
    [
        ("high", RunStatus.COMPLETE, False),
        ("high", RunStatus.ERROR, False),
        ("max", RunStatus.CANCELLED, True),
    ],
)
def test_upgrade_waits_for_fast_photo(
    app_client: TestClient,
    db: Session,
    sessions: sessionmaker[Session],
    storage: S3Storage,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tier: str,
    outcome: RunStatus,
    late_callback: bool,
) -> None:
    from app.models.base import utcnow
    from app.models.scene import Scene, SceneScan, Sensor
    from app.services import scan_build

    place = Scene(name="Archive", phone_owned=True)
    db.add(place)
    db.flush()
    sensor = Sensor(scene_id=place.id, name="Phone", kind="phone", simulated=False)
    db.add(sensor)
    db.flush()
    scan = SceneScan(scene_id=place.id, sensor_id=sensor.id, stopped_at=utcnow())
    db.add(scan)
    db.commit()
    path = f"/api/v1/scenes/{place.id}"
    payload = {"quality": "fast", "keepImproving": False, "scanId": str(scan.id)}
    assert app_client.post(path + "/build", headers=PHONE, json=payload).status_code == 200
    payload["quality"] = tier
    with monkeypatch.context() as patch:
        if late_callback:
            patch.setattr(scan_build, "archive_ready", Mock())
        cid = uuid.UUID(upload(app_client, scan.id))
    if late_callback:
        # Upgrade wins the scan lock after the file commits but before archive_ready.
        assert app_client.post(path + "/build", headers=ADMIN, json=payload).status_code == 200
        scan_build.archive_ready(db, cid, BackgroundTasks())
        db.commit()
    photo = db.scalars(select(Job)).one()
    assert photo.id == uuid.uuid5(cid, "photo-fullres")
    worker = Worker(sessions, storage, WorkerConfig(workdir_root=tmp_path))
    for status in (RunStatus.NOT_STARTED, RunStatus.IN_PROGRESS):
        db.expire_all()
        assert photo.status == status
        result = app_client.post(path + "/build", headers=ADMIN, json=payload)
        assert result.status_code == 200, result.text
        assert result.json()["upgradeQuality"] == tier
        assert result.json()["quality"] == "fast" and result.json()["buildJobId"] is None
        assert scan.upgrade_job_id is None
        assert db.scalars(select(Job)).one() == photo
        assert worker.claim() == (photo.id if status == RunStatus.NOT_STARTED else None)

    photo.status = outcome
    db.commit()
    assert anything_claimable(db)
    # A fresh worker picks up the request even if the first one stopped after the pass.
    next_worker = Worker(sessions, storage, WorkerConfig(workdir_root=tmp_path))
    job_id = next_worker.claim()
    assert job_id and job_id != photo.id
    db.expire_all()
    job = db.get(Job, job_id)
    assert job and job.capture_id == cid and job.recipe == "photo-reconstruct"
    assert job.params == recipes.scan_params(tier)
    assert scan.upgrade_job_id == job.id and scan.build_job_id is None and scan.quality == "fast"
    job.status = RunStatus.COMPLETE
    db.commit()
    db.expire_all()
    result = app_client.get(path, headers=ADMIN).json()
    assert result["quality"] == tier and result["buildJobId"] == str(job_id)
    assert result["upgradeQuality"] is None
    assert next_worker.claim() is None
