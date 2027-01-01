"""live-clarity: the automatic mesh build, its progress, Make it better and activity spans."""

from __future__ import annotations

import json
import secrets
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import numpy as np
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import _db
from app.api.v1 import scenes
from app.api.v1.scenes import append
from app.main import create_app
from app.models import Capture, CaptureFile, Job
from app.models.enums import CaptureKind, RunStatus, UploadStatus
from app.models.job import JobStep
from app.models.scene import Scene, ScenePreview, SceneScan, Sensor
from app.schemas import scene as s
from app.schemas.capture import CaptureFilePartsRequest
from app.services import captures, scan_progress, worker_wake
from app.services.relocalize import apply, matrix
from app.services.scene_history import publisher, visible_elements
from app.storage import S3Storage, get_storage
from app.worker import mesh_publish
from app.worker.runner import JobSupervisor
from tests.test_phone_app_access import ADMIN, PHONE, settings
from tests.test_phone_on_demand import upload
from tests.test_worker import config
from tests.test_worker_stops import claimed
from tests.worker_stages import tiny_glb

ROOT = "/api/v1/scenes"
STARTED = datetime(2026, 12, 25, 20, 43, tzinfo=UTC)


@pytest.fixture
def client(
    db: Session, storage: S3Storage, monkeypatch: pytest.MonkeyPatch
) -> Iterator[TestClient]:
    monkeypatch.setattr(worker_wake, "schedule", Mock())
    app = create_app(settings())
    app.dependency_overrides[_db] = lambda: db
    app.dependency_overrides[get_storage] = lambda: storage
    config_ = app.state.settings
    config_.livekit_api_key = secrets.token_hex(10)
    config_.livekit_api_secret = secrets.token_hex(32)
    config_.livekit_url = "ws://localhost"
    with TestClient(app) as test_client:
        yield test_client


def stopped_scan(client: TestClient) -> tuple[str, uuid.UUID]:
    scan = uuid.uuid4()
    grant = client.post(ROOT + "/phone", headers=PHONE, json={"name": "Room", "scanId": str(scan)})
    assert grant.status_code in (200, 201), grant.text
    place = grant.json()["sceneId"]
    assert client.post(f"{ROOT}/phone/{scan}/stop", headers=PHONE).status_code == 200
    return place, scan


@pytest.mark.parametrize("before", [True, False])
def test_build_without_quality_queues_the_automatic_mesh(
    client: TestClient, db: Session, before: bool
) -> None:
    place, scan = stopped_scan(client)
    url = f"{ROOT}/{place}/build"
    if before:
        early = client.post(url, headers=PHONE, json={"scanId": str(scan)})
        assert early.status_code == 200, early.text
        assert early.json()["quality"] == "auto" and early.json()["buildJobId"] is None
        assert not db.scalar(select(Job))
    cid = upload(client, scan)
    result = client.post(url, headers=PHONE, json={"scanId": str(scan)})
    assert result.status_code == 200, result.text
    job = db.scalars(select(Job)).one()
    assert job.recipe == "photo-mesh" and job.recipe_version == "1" and job.params == {}
    assert job.id == uuid.uuid5(uuid.UUID(cid), "photo-mesh")
    assert result.json()["quality"] == "auto" and result.json()["buildJobId"] == str(job.id)
    # keepImproving omitted leaves the place's setting alone.
    assert result.json()["keepImproving"] is False
    # Quality "auto" spelled out is the same request; build 57's choices are refused now.
    assert client.post(url, headers=PHONE, json={"scanId": str(scan), "quality": "auto"}).json()[
        "buildJobId"
    ] == str(job.id)
    refused = client.post(
        url, headers=PHONE, json={"scanId": str(scan), "quality": "high", "keepImproving": False}
    )
    assert refused.status_code == 409
    assert len(db.scalars(select(Job)).all()) == 1


def test_build_57_choices_keep_their_recipes(client: TestClient, db: Session) -> None:
    place, scan = stopped_scan(client)
    upload(client, scan)
    body = {"scanId": str(scan), "quality": "high", "keepImproving": True}
    result = client.post(f"{ROOT}/{place}/build", headers=PHONE, json=body)
    assert result.status_code == 200, result.text
    assert db.scalars(select(Job)).one().recipe == "photo-reconstruct"
    assert result.json()["keepImproving"] is True


def progress(client: TestClient, place: str, scan: uuid.UUID) -> dict[str, Any]:
    response = client.get(f"{ROOT}/{place}/scans/{scan}/progress", headers=PHONE)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def test_progress_walks_the_step_bar(client: TestClient, db: Session) -> None:
    scan = uuid.uuid4()
    grant = client.post(ROOT + "/phone", headers=PHONE, json={"name": "Room", "scanId": str(scan)})
    place = grant.json()["sceneId"]
    assert progress(client, place, scan)["step"] == "preparing"
    client.post(f"{ROOT}/phone/{scan}/stop", headers=PHONE)
    assert progress(client, place, scan)["step"] == "preparing"
    reported = client.post(
        f"{ROOT}/{place}/scans/{scan}/upload-progress", headers=PHONE, json={"fraction": 0.42}
    )
    assert reported.status_code == 200, reported.text
    assert reported.json()["step"] == "uploading" and reported.json()["fraction"] == 0.42
    assert (
        client.post(
            f"{ROOT}/{place}/scans/{scan}/upload-progress", headers=PHONE, json={"fraction": 1.5}
        ).status_code
        == 422
    )
    client.post(f"{ROOT}/{place}/build", headers=PHONE, json={"scanId": str(scan)})
    upload(client, scan)
    client.post(f"{ROOT}/{place}/build", headers=PHONE, json={"scanId": str(scan)})
    job = db.scalars(select(Job)).one()
    assert progress(client, place, scan)["step"] == "aligning"
    rows = [
        JobStep(job_id=job.id, stage_id=stage, ordinal=i, impl=impl, status=RunStatus.NOT_STARTED)
        for i, (stage, impl) in enumerate(
            [("normalize", "phone_frames"), ("pose", "colmap"), ("mesh", "textured_mesh_lods")]
        )
    ]
    db.add_all(rows)
    db.commit()
    rows[0].status = rows[1].status = RunStatus.COMPLETE
    rows[2].status = RunStatus.IN_PROGRESS
    rows[2].metrics = {"modelPhase": "mesh", "progress": {"done": 2, "total": 5}}
    db.commit()
    now = progress(client, place, scan)
    assert (now["step"], now["fraction"]) == ("meshing", 0.4)
    rows[2].metrics = {"modelPhase": "texture", "progress": {"done": 0, "total": 1}}
    db.commit()
    assert progress(client, place, scan)["step"] == "texturing"
    rows[2].metrics = {"modelPhase": "export", "progress": {"done": 2, "total": 3}}
    db.commit()
    assert progress(client, place, scan)["fraction"] == 0.75
    rows[2].status = RunStatus.ERROR
    job.status = RunStatus.ERROR
    db.commit()
    failed = progress(client, place, scan)
    assert failed["step"] == "failed" and failed["failedStep"] == "texturing"
    assert failed["error"] == "Texturing failed"
    rows[2].metrics = {}
    db.commit()
    assert progress(client, place, scan)["error"] == "Mesh failed"
    job.error = "stage 'mesh' failed: quality gate surface-fit: measured 0.4, limit 0.55 -- bent"
    db.commit()
    assert progress(client, place, scan)["error"] == "Scan again"
    job.error = None
    db.commit()
    rows[1].status, rows[2].status = RunStatus.ERROR, RunStatus.NOT_STARTED
    db.commit()
    assert progress(client, place, scan)["error"] == "Alignment failed"
    job.status = RunStatus.COMPLETE
    db.commit()
    done = progress(client, place, scan)
    assert done["step"] == "ready" and done["improve"] is None


def test_presigning_ahead_never_raises_upload_progress(monkeypatch: pytest.MonkeyPatch) -> None:
    db = Mock(spec=Session)
    storage = Mock(spec=S3Storage)
    storage.presign_part.return_value = "https://storage.example.test/part"
    capture = Capture(id=uuid.uuid4(), kind=CaptureKind.VIDEO)
    file = CaptureFile(
        id=uuid.uuid4(),
        capture_id=capture.id,
        filename="capture.hexcap",
        storage_key=f"captures/{uuid.uuid4()}",
        status=UploadStatus.IN_PROGRESS,
        parts_total=100,
        parts_completed=0,
        upload_id="multipart",
        bytes=100 * 8 * 1024**2,
        updated_at=datetime.now(UTC),
    )
    capture.files = [file]
    db.get.return_value = file
    captures.presign_parts(
        db, storage, capture.id, file.id, CaptureFilePartsRequest(first_part_number=37)
    )
    db.get.return_value = capture
    scan = SceneScan(capture_id=capture.id, stopped_at=STARTED)
    monkeypatch.setattr(scenes, "owned_scan", Mock(return_value=scan))

    def post(**body: object) -> s.ScanProgress:
        return scenes.upload_progress(
            uuid.uuid4(), uuid.uuid4(), s.UploadProgress.model_validate(body), Mock(), db
        )

    shown = post(fraction=0.10)
    assert (shown.step, shown.fraction) == ("uploading", 0.10)
    scan.upload_fraction = None
    assert scan_progress.upload_progress(db, scan).fraction == 0
    assert file.bytes is not None
    report = post(fraction=0.36, confirmedBytes=file.bytes // 10, bytesPerSecond=6_100_000)
    assert post(fraction=0.05, confirmedBytes=file.bytes // 20) == report
    assert report.fraction == 0.1
    assert report.bytes_per_second == 6_100_000 and report.total_bytes == file.bytes
    scan.upload_reported_at = datetime.now(UTC) - timedelta(minutes=2)
    assert scan_progress.upload_progress(db, scan).bytes_per_second is None
    file.status = UploadStatus.ABORTED
    failed = scan_progress.upload_progress(db, scan)
    assert (failed.step, failed.failed_step, failed.error) == (
        "failed",
        "uploading",
        "Upload failed",
    )
    file.status = UploadStatus.COMPLETE
    assert scan_progress.upload_progress(db, scan).fraction == 1.0


def test_progress_is_the_scans_own(client: TestClient) -> None:
    mine = {**PHONE, "X-Hex-Phone-Instance": str(uuid.uuid4())}
    scan = uuid.uuid4()
    grant = client.post(ROOT + "/phone", headers=mine, json={"name": "Room", "scanId": str(scan)})
    place = grant.json()["sceneId"]
    url = f"{ROOT}/{place}/scans/{scan}/progress"
    assert client.get(url, headers=mine).status_code == 200
    other = {**PHONE, "X-Hex-Phone-Instance": str(uuid.uuid4())}
    assert client.get(url, headers=other).status_code == 404
    assert (
        client.get(f"{ROOT}/{place}/scans/{uuid.uuid4()}/progress", headers=mine).status_code == 404
    )
    assert client.get(url).status_code == 401
    assert client.get(url, headers=ADMIN).status_code == 200


def finished_build(client: TestClient, db: Session) -> tuple[str, uuid.UUID, SceneScan]:
    place, scan = stopped_scan(client)
    upload(client, scan)
    client.post(f"{ROOT}/{place}/build", headers=PHONE, json={"scanId": str(scan)})
    row = db.scalars(select(SceneScan).where(SceneScan.id == scan)).one()
    assert row.stopped_at is not None
    row.started_at = row.stopped_at - timedelta(minutes=4)
    job = db.scalars(select(Job)).one()
    job.status = RunStatus.COMPLETE
    db.commit()
    return place, scan, row


def test_only_the_option_that_improves_a_scan_is_offered(client: TestClient, db: Session) -> None:
    place, scan, _ = finished_build(client, db)
    response = client.get(f"{ROOT}/{place}/scans/{scan}/improve-options", headers=PHONE)
    assert response.status_code == 200, response.text
    options = response.json()["options"]
    assert [o["id"] for o in options] == ["area"]
    assert [o["label"] for o in options] == ["Focus area"]
    for option in options:
        low, high = option["usd"]
        assert 0 < low < high < 20 and option["minutes"] > 0
    assert [o["needsFocus"] for o in options] == [True]


def test_improve_queues_a_photo_mesh_variant(client: TestClient, db: Session) -> None:
    place, scan, row = finished_build(client, db)
    url = f"{ROOT}/{place}/scans/{scan}/improve"
    accepted = client.post(url, headers=PHONE, json={"option": "detail"})
    assert accepted.status_code == 202, accepted.text
    job = db.get(Job, uuid.UUID(accepted.json()["jobId"]))
    assert job is not None and job.recipe == "photo-mesh"
    assert job.params["mesh"]["densify_resolution_level"] == 0
    assert job.params["normalize"]["max_frames"] == 500
    db.refresh(row)
    assert row.improve_job_id == job.id and row.improve_option == "detail"
    # One run of a capture at a time.
    again = client.post(url, headers=PHONE, json={"option": "texture"})
    assert again.status_code == 409 and again.json()["detail"] == "Build in progress"
    shown = progress(client, place, scan)
    assert shown["step"] == "ready" and shown["improve"]["step"] == "aligning"


def test_focus_area_goes_to_the_capture_frame(client: TestClient, db: Session) -> None:
    place, scan, row = finished_build(client, db)
    row.pose = [1.0, 0.0, 2.0, 0.0, 0.0, 0.0, 1.0]
    db.commit()
    url = f"{ROOT}/{place}/scans/{scan}/improve"
    assert client.post(url, headers=PHONE, json={"option": "area"}).status_code == 422
    assert (
        client.post(
            url,
            headers=PHONE,
            json={"option": "detail", "focus": {"center": [0, 0, 0], "radiusM": 1}},
        ).status_code
        == 422
    )
    body = {"option": "area", "focus": {"center": [1.5, 0.2, 2.0], "radiusM": 0.8}}
    accepted = client.post(url, headers=PHONE, json=body)
    assert accepted.status_code == 202, accepted.text
    job = db.get(Job, uuid.UUID(accepted.json()["jobId"]))
    assert job is not None
    focus = job.params["mesh"]["focus"]
    assert focus == job.params["normalize"]["focus"]
    np.testing.assert_allclose(focus["center"], [0.5, 0.2, 0.0], atol=1e-9)
    assert focus["radiusM"] == 0.8


def test_improve_respects_the_per_job_cost_cap(client: TestClient, db: Session) -> None:
    place, scan, _ = finished_build(client, db)
    client.app.state.settings.worker_job_cost_cap_usd = 1.0  # type: ignore[attr-defined]
    refused = client.post(
        f"{ROOT}/{place}/scans/{scan}/improve", headers=PHONE, json={"option": "detail"}
    )
    assert refused.status_code == 409 and "cost cap" in refused.json()["detail"]


def test_activity_merges_revisions_closer_than_five_seconds(
    client: TestClient, db: Session
) -> None:
    head = Scene(id=uuid.uuid4(), name="Room")
    db.add(head)
    db.flush()
    for offset in (0, 2, 8, 30, 33, 34.5, 120):
        at = STARTED + timedelta(seconds=offset)
        element = s.ElementCreate(
            id=f"note:{offset}",
            class_name="note",
            layer="notes",
            pose=[0, 0, 0, 0, 0, 0, 1],
            bounds=[0, 0, 0, 1, 1, 1],
            provenance="observed",
            evidence_refs=[],
        )
        append(db, head, s.RevisionCreate(op="upsert", element=element, effective_at=at), at)
    db.commit()
    response = client.get(f"{ROOT}/{head.id}/activity", headers=ADMIN)
    assert response.status_code == 200, response.text
    spans = [
        (datetime.fromisoformat(x["start"]), datetime.fromisoformat(x["end"]))
        for x in response.json()["spans"]
    ]
    expected = [(0, 2), (8, 8), (30, 34.5), (120, 120)]
    assert spans == [
        (STARTED + timedelta(seconds=a), STARTED + timedelta(seconds=b)) for a, b in expected
    ]
    assert datetime.fromisoformat(response.json()["lastChangeAt"]) == STARTED + timedelta(
        seconds=120
    )
    window = client.get(
        f"{ROOT}/{head.id}/activity",
        headers=ADMIN,
        params={
            "from": (STARTED + timedelta(seconds=5)).isoformat(),
            "to": (STARTED + timedelta(seconds=40)).isoformat(),
        },
    ).json()
    assert len(window["spans"]) == 2
    assert client.get(f"{ROOT}/{head.id}/activity").status_code == 401
    empty = Scene(id=uuid.uuid4(), name="Empty")
    db.add(empty)
    db.commit()
    assert client.get(f"{ROOT}/{empty.id}/activity", headers=ADMIN).json() == {
        "spans": [],
        "lastChangeAt": None,
        "sensors": [],
    }


# --- publishing -------------------------------------------------------------------


def mesh_place(db: Session) -> tuple[Scene, SceneScan, Capture]:
    head = Scene(id=uuid.uuid4(), name="Office", phone_owned=True)
    phone = Sensor(id=uuid.uuid4(), scene_id=head.id, name="iPhone", kind="phone", simulated=False)
    capture = Capture(slug=f"hex-{uuid.uuid4()}", name="Office", kind=CaptureKind.VIDEO)
    db.add_all([head, capture])
    db.flush()
    db.add(phone)
    db.flush()
    scan = SceneScan(
        id=uuid.uuid4(),
        scene_id=head.id,
        sensor_id=phone.id,
        started_at=STARTED,
        stopped_at=STARTED + timedelta(minutes=4),
        quality="auto",
        pose=[1.0, 0.0, 2.0, 0.0, 0.0, 0.0, 1.0],
        capture_id=capture.id,
    )
    db.add(scan)
    db.commit()
    return head, scan, capture


def levels(directory: Path, lods: list[int], focus: dict[str, Any] | None = None) -> Path:
    directory.mkdir(parents=True)
    rows = []
    for lod in lods:
        (directory / f"lod{lod}.glb").write_bytes(tiny_glb(10 * (lod + 1)))
        rows.append(
            {
                "lod": lod,
                "file": f"lod{lod}.glb",
                "triangles": 10 * (lod + 1),
                "textureMax": 2048,
                "bounds": [0, 0, 0, 1, 1, 1],
            }
        )
    document = {"schema": "mesh-lods/1", "frame": "capture", "focus": focus, "lods": rows}
    (directory / "real.json").write_text(json.dumps(document))
    return directory


BLOCKS = b"TVBK" + bytes(range(256)) * 20


def with_blocks(made: Path) -> Path:
    """`made`, its finest level also cut into detail blocks."""
    (made / "room.blocks").write_bytes(BLOCKS)
    document = json.loads((made / "real.json").read_text())
    document["blocks"] = {"file": "room.blocks", "triangles": 20, "bounds": [0, 0, 0, 1, 1, 1]}
    (made / "real.json").write_text(json.dumps(document))
    return made


def block_files(db: Session, place: uuid.UUID) -> list[s.ElementRead]:
    now = datetime.now(tz=UTC)
    return visible_elements(db, place, now, now, layer="real", class_name="mesh-blocks")


def meshes(db: Session, head: Scene) -> dict[str, s.ElementRead]:
    now = datetime.now(tz=UTC)
    return {
        e.id: e
        for e in visible_elements(db, head.id, now, now, layer="real", class_name="mesh-lod")
    }


def test_publish_writes_mesh_lod_elements_and_a_rebuild_supersedes(
    db: Session, tmp_path: Path, client: TestClient
) -> None:
    head, scan, capture = mesh_place(db)
    first = uuid.uuid4()
    mesh_publish.publish(db, capture.id, first, levels(tmp_path / "a", [0, 1]))
    db.commit()
    sensor = str(scan.sensor_id)
    found = meshes(db, head)
    assert sorted(found) == [f"real:{sensor}:lod0", f"real:{sensor}:lod1"]
    coarse = found[f"real:{sensor}:lod0"]
    assert (coarse.layer, coarse.class_name, coarse.lod, coarse.triangles) == (
        "real",
        "mesh-lod",
        0,
        10,
    )
    assert coarse.url == f"/api/v1/scenes/{head.id}/previews/{coarse.version}"
    assert coarse.pose == [1.0, 0.0, 2.0, 0.0, 0.0, 0.0, 1.0]
    assert coarse.bounds == [1.0, 0.0, 2.0, 2.0, 1.0, 3.0]
    assert publisher(coarse.id) == sensor
    blob = db.get(ScenePreview, (head.id, coarse.version))
    assert blob is not None and blob.content == tiny_glb(10)
    served = client.get(coarse.url, headers=ADMIN)
    assert served.status_code == 200 and served.content[:4] == b"glTF"
    snapshot = client.get(f"{ROOT}/{head.id}/snapshot", headers=ADMIN).json()
    assert {e["id"] for e in snapshot["elements"] if e["class"] == "mesh-lod"} == set(found)
    # A detail rebuild with only a coarse level supersedes lod 0 and removes lod 1.
    mesh_publish.publish(db, capture.id, uuid.uuid4(), levels(tmp_path / "b", [0]))
    db.commit()
    again = meshes(db, head)
    assert list(again) == [f"real:{sensor}:lod0"]
    assert again[f"real:{sensor}:lod0"].version > coarse.version
    # A focus build adds a finer tile and supersedes nothing.
    job = uuid.uuid4()
    focus = {"center": [0.5, 0.5, 0.5], "radiusM": 0.5}
    mesh_publish.publish(db, capture.id, job, levels(tmp_path / "c", [2], focus))
    db.commit()
    tiles = meshes(db, head)
    assert sorted(tiles) == [f"real:{sensor}:focus:{job.hex[:12]}:lod2", f"real:{sensor}:lod0"]


def test_a_model_in_blocks_is_read_in_parts_and_goes_with_its_build(
    db: Session, tmp_path: Path, client: TestClient
) -> None:
    head, scan, capture = mesh_place(db)
    body = BLOCKS
    made = with_blocks(levels(tmp_path / "a", [0, 1]))
    mesh_publish.publish(db, capture.id, uuid.uuid4(), made)
    db.commit()
    (element,) = block_files(db, head.id)
    coarse = meshes(db, head)[f"real:{scan.sensor_id}:lod0"]
    assert element.id == f"real:{scan.sensor_id}:blocks"
    # The viewer uses blocks only beside levels of the same build.
    assert element.evidence_refs == coarse.evidence_refs
    assert element.pose == coarse.pose and element.bounds == coarse.bounds
    url = element.url or ""
    part = client.get(url, headers={**ADMIN, "Range": "bytes=10-99"})
    assert part.status_code == 206 and part.content == body[10:100]
    assert part.headers["content-range"] == f"bytes 10-99/{len(body)}"
    assert part.headers["cache-control"] == "private, no-store"
    tail = client.get(url, headers={**ADMIN, "Range": "bytes=5100-65535"})
    assert tail.status_code == 206 and tail.content == body[5100:]
    assert client.get(url, headers={**ADMIN, "Range": "bytes=9999-10000"}).status_code == 416
    assert client.get(url, headers=ADMIN).content == body
    # A level stored in its row is sent whole, as ever.
    assert client.get(coarse.url or "", headers={**ADMIN, "Range": "bytes=0-9"}).status_code == 200
    # Hidden or deleted with the scan, in parts too.
    scan.deleted_at = datetime.now(tz=UTC)
    db.commit()
    assert client.get(url, headers={**ADMIN, "Range": "bytes=10-99"}).status_code == 404
    scan.deleted_at = None
    db.commit()
    # A build without blocks takes the old ones away.
    mesh_publish.publish(db, capture.id, uuid.uuid4(), levels(tmp_path / "b", [0, 1]))
    db.commit()
    assert block_files(db, head.id) == []


def test_publish_refuses_a_deleted_scan_and_bad_documents(db: Session, tmp_path: Path) -> None:
    head, scan, capture = mesh_place(db)
    with pytest.raises(mesh_publish.MeshRefusedError, match="no mesh levels"):
        mesh_publish.publish(db, capture.id, uuid.uuid4(), levels(tmp_path / "a", []))
    bad = levels(tmp_path / "b", [0])
    document = json.loads((bad / "real.json").read_text())
    document["lods"][0]["file"] = "../x.glb"
    (bad / "real.json").write_text(json.dumps(document))
    with pytest.raises(mesh_publish.MeshRefusedError, match="invalid level file"):
        mesh_publish.publish(db, capture.id, uuid.uuid4(), bad)
    scan.deleted_at = datetime.now(tz=UTC)
    db.commit()
    with pytest.raises(mesh_publish.MeshRefusedError, match="deleted"):
        mesh_publish.publish(db, capture.id, uuid.uuid4(), levels(tmp_path / "c", [0]))
    assert not meshes(db, head)


@pytest.mark.parametrize("kept", [None, "it covers 61% of the LiDAR, the model shown 100%"])
def test_the_worker_publishes_a_finished_mesh_run(
    db: Session,
    sessions: sessionmaker[Session],
    storage: S3Storage,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kept: str | None,
) -> None:
    monkeypatch.setattr(mesh_publish, "lost_too_much", lambda *_: kept)
    head, scan, capture = mesh_place(db)
    capture.metadata_ = {"bundleFormat": "hex-capture-v1"}
    capture.files = [
        CaptureFile(
            filename="capture.hexcap",
            content_type="application/x-hex-capture",
            storage_key=f"captures/{uuid.uuid4()}/capture.hexcap",
            status=UploadStatus.COMPLETE,
        )
    ]
    job = Job(
        id=uuid.uuid4(), capture_id=capture.id, recipe="t-mesh", recipe_version="1", params={}
    )
    db.add(job)
    scan.build_job_id = job.id
    db.commit()
    claimed(sessions, job)
    assert JobSupervisor(sessions, storage, config(tmp_path)).run(job.id) == "complete"
    db.expire_all()
    done = db.get(Job, job.id)
    assert done is not None and done.status is RunStatus.COMPLETE, done.error if done else None
    found = meshes(db, head)
    assert sorted(e.lod or 0 for e in found.values()) == ([] if kept else [0, 1])
    assert scan_progress.job_progress(db, done).step == "ready"
    # No photo arrived while it was recorded: the pass that adds them is next in line, also
    # when the model shown before stayed.
    follow = select(Job).where(Job.capture_id == capture.id, Job.id != job.id)
    queued = db.scalars(follow).all()
    assert [(j.recipe, j.status) for j in queued] == [("photo-fullres", RunStatus.NOT_STARTED)]


def test_bounds_follow_the_scan_pose() -> None:
    transform = matrix([1.0, 0.0, 2.0, 0.0, 0.0, 0.0, 1.0])
    assert apply(transform, np.array([[0.0, 0.0, 0.0]]))[0].tolist() == [1.0, 0.0, 2.0]


def test_progress_knows_every_mesh_stage_the_pipeline_has() -> None:
    from app.worker.pipeline_bridge import MESH_IMPLS

    assert set(MESH_IMPLS) == scan_progress.MESH_IMPLS


# --- iOS worker requests (contracts.md, "iOS worker requests" 1, 2, 4, 5) -------------


SESSION = {
    "arSessionId": str(uuid.uuid4()),
    "previousScanId": str(uuid.uuid4()),
    "walkedM": 12.5,
    "trackingResets": 1,
    "relocalized": True,
    "relocalizedAt": "2026-12-25T20:44:00Z",
}
LOCATION = {
    "latitude": 37.0,
    "longitude": -122.0,
    "horizontalAccuracyM": 4.0,
    "headingDeg": 271.5,
    "headingAccuracyDeg": 10.0,
}


def test_scan_start_accepts_the_new_phones_heading_and_session(
    client: TestClient, db: Session
) -> None:
    # The fields are place-scenes' (place_graph.remember_*); this pins that the build the
    # live-clarity phone sends is accepted on both start paths.
    scan = uuid.uuid4()
    body = {"name": "Room", "scanId": str(scan), "location": LOCATION, **SESSION}
    started = client.post(ROOT + "/phone", headers=PHONE, json=body)
    assert started.status_code == 201, started.text
    row = db.get(SceneScan, scan)
    assert row is not None and row.heading_deg == 271.5
    assert row.ar_session_id == SESSION["arSessionId"] and row.walked_m == 12.5
    assert client.post(f"{ROOT}/phone/{scan}/stop", headers=PHONE).status_code == 200
    again = uuid.uuid4()
    direct = client.post(
        ROOT + "/phone",
        headers=PHONE,
        json={
            "name": "Room",
            "scanId": str(again),
            "placeId": started.json()["sceneId"],
            "location": LOCATION,
            "arSessionId": SESSION["arSessionId"],
            "trackingResets": 2,
        },
    )
    assert direct.status_code == 201, direct.text
    joined = db.get(SceneScan, again)
    assert joined is not None and joined.tracking_resets == 2
    bad = {**body, "scanId": str(uuid.uuid4()), "location": {**LOCATION, "headingDeg": 360}}
    assert client.post(ROOT + "/phone", headers=PHONE, json=bad).status_code == 422


def test_stop_without_an_upload_realigns_the_place(
    client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services import place_graph

    calls: list[tuple[uuid.UUID, uuid.UUID]] = []
    applied: list[uuid.UUID] = []

    def compare(_db: Session, place: uuid.UUID, scan: uuid.UUID) -> Any:
        calls.append((place, scan))
        return place_graph.Comparison(place, scan, [], {})

    monkeypatch.setattr(place_graph, "compare", compare)
    monkeypatch.setattr(place_graph, "apply_plan", lambda _db, plan: applied.append(plan.scan_id))
    place, scan = stopped_scan(client)
    assert calls == [(uuid.UUID(place), scan)] and applied == [scan]
    # A second Stop is a no-op; a scan with an archive waits for its build instead.
    assert client.post(f"{ROOT}/phone/{scan}/stop", headers=PHONE).status_code == 200
    other = uuid.uuid4()
    client.post(ROOT + "/phone", headers=PHONE, json={"name": "Room", "scanId": str(other)})
    upload(client, other)
    client.post(f"{ROOT}/phone/{other}/stop", headers=PHONE)
    assert len(calls) == 1


def test_stop_answers_before_the_realign_and_compares_without_the_place_lock(
    client: TestClient, db: Session, engine: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy import text

    from app.services import place_graph

    seen: list[tuple[bool, bool]] = []

    def compare(_db: Session, place: uuid.UUID, scan: uuid.UUID) -> Any:
        # Another connection: Stop has committed, and nobody holds the place row.
        with engine.connect() as other:
            other.execute(text("SET lock_timeout = '1s'"))
            stopped = other.execute(
                text("SELECT stopped_at IS NOT NULL FROM scene_scans WHERE id = :id"),
                {"id": scan},
            ).scalar()
            free = other.execute(
                text("SELECT true FROM scenes WHERE id = :id FOR UPDATE NOWAIT"), {"id": place}
            ).scalar()
            other.rollback()
        seen.append((bool(stopped), bool(free)))
        return place_graph.Comparison(place, scan, [], {})

    monkeypatch.setattr(place_graph, "compare", compare)
    monkeypatch.setattr(place_graph, "apply_plan", lambda *_: {})
    order: list[str] = []
    from app.api.v1 import scenes

    original = scenes.realign_without_upload

    def task(*args: Any) -> None:
        order.append("realign")
        original(*args)

    monkeypatch.setattr(scenes, "realign_without_upload", task)
    scan = uuid.uuid4()
    client.post(ROOT + "/phone", headers=PHONE, json={"name": "Room", "scanId": str(scan)})
    stopped = client.post(f"{ROOT}/phone/{scan}/stop", headers=PHONE)
    assert stopped.status_code == 200
    # Queued as a background task (run after the response is sent), not inside Stop.
    assert order == ["realign"] and seen == [(True, True)]


def test_a_failed_realign_never_fails_stop(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services import place_graph

    def boom(*_: Any) -> None:
        raise RuntimeError("no views")

    monkeypatch.setattr(place_graph, "compare", boom)
    scan = uuid.uuid4()
    grant = client.post(ROOT + "/phone", headers=PHONE, json={"name": "Room", "scanId": str(scan)})
    stopped = client.post(f"{ROOT}/phone/{scan}/stop", headers=PHONE)
    assert stopped.status_code == 200 and stopped.json()["id"] == grant.json()["sceneId"]


def realign_place(db: Session, others: int) -> tuple[Scene, list[SceneScan]]:
    head = Scene(id=uuid.uuid4(), name="House", phone_owned=True)
    db.add(head)
    db.flush()
    scans = []
    for i in range(others + 1):
        phone = Sensor(
            id=uuid.uuid4(), scene_id=head.id, name=f"p{i}", kind="phone", simulated=False
        )
        db.add(phone)
        db.flush()
        scan = SceneScan(
            id=uuid.uuid4(),
            scene_id=head.id,
            sensor_id=phone.id,
            started_at=STARTED + timedelta(minutes=i),
            stopped_at=STARTED + timedelta(minutes=i, seconds=30),
            pose=[0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0],
            result="new",
            scene_group=None,
        )
        db.add(scan)
        scans.append(scan)
    db.commit()
    return head, scans


def test_compare_reads_only_the_most_recent_scans_within_its_budget(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services import place_graph

    head, scans = realign_place(db, 4)
    newest = scans[-1]
    read: list[list[uuid.UUID]] = []
    solved: list[int] = []

    def views(_db: Session, _place: uuid.UUID, chosen: list[SceneScan], *_: Any) -> Any:
        read.append([x.id for x in chosen])
        return {x.id: [object()] for x in chosen}

    monkeypatch.setattr(place_graph, "scan_views", views)
    monkeypatch.setattr(place_graph, "vocabulary", lambda _v: (None, None))
    monkeypatch.setattr(place_graph, "describe", lambda *_: np.ones(1))
    monkeypatch.setattr(place_graph, "solve", lambda *_: solved.append(1))
    monkeypatch.setattr(place_graph, "agree", lambda *_: None)
    plan = place_graph.compare(db, head.id, newest.id, max_scans=2)
    # The scan itself, then its two most recent neighbours, never the oldest two.
    assert read == [[newest.id, scans[3].id, scans[2].id]]
    assert len(solved) == 2 and not plan.candidates
    solved.clear()
    plan = place_graph.compare(db, head.id, newest.id, budget_s=0)
    assert not solved and {t["skipped"] for t in plan.tried} == {"budget"}


def test_one_scan_cannot_use_up_the_time_of_the_others(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services import place_graph

    head, scans = realign_place(db, 4)
    clock = [0.0]
    shares: list[float] = []

    def agree(_mine: Any, _theirs: Any, deadline: float, _found: Any) -> None:
        shares.append(deadline - clock[0])
        clock[0] = deadline + 0.01  # a comparison stops just after its time is up

    monkeypatch.setattr(
        place_graph, "scan_views", lambda _db, _p, chosen, *_: {x.id: [object()] for x in chosen}
    )
    monkeypatch.setattr(place_graph, "vocabulary", lambda _v: (None, None))
    monkeypatch.setattr(place_graph, "describe", lambda *_: np.ones(1))
    monkeypatch.setattr(place_graph, "solve", lambda *_: None)
    monkeypatch.setattr(place_graph, "agree", agree)
    monkeypatch.setattr("app.services.place_graph.time.monotonic", lambda: clock[0])
    plan = place_graph.compare(db, head.id, scans[-1].id, budget_s=20)
    assert shares == pytest.approx([5, 5, 5, 5], abs=0.1)
    assert len(plan.tried) == 4 and not any("skipped" in t for t in plan.tried)


def test_a_finished_build_compares_for_longer_and_outside_a_transaction(
    db: Session, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from app.scripts import realign_scan
    from app.services import place_graph

    _head, scans = realign_place(db, 1)
    capture = Capture(
        id=uuid.uuid4(), slug=f"hex-{uuid.uuid4()}", name="Scan", kind=CaptureKind.VIDEO
    )
    db.add(capture)
    db.flush()
    scans[-1].capture_id = capture.id
    db.commit()
    budgets: list[float] = []
    applied: list[bool] = []

    def compare(
        _db: Session, place: uuid.UUID, scan: uuid.UUID, *, budget_s: float, again: bool = False
    ) -> Any:
        budgets.append(budget_s)
        return place_graph.Comparison(place, scan, [], {})

    def apply_plan(session: Session, _plan: Any) -> Any:
        applied.append(session.in_transaction())
        return {"moves": [], "merged": [], "batch": "b"}

    monkeypatch.setattr(place_graph, "compare", compare)
    monkeypatch.setattr(place_graph, "apply_plan", apply_plan)
    place_graph.realign_capture(db, capture.id)
    # The read's transaction is over before the write takes its lock.
    assert applied == [False]
    assert budgets == [place_graph.BUILT_BUDGET_S] and budgets[0] > place_graph.REALIGN_BUDGET_S

    # By hand: the same comparison, and nothing written unless asked.
    monkeypatch.setattr(realign_scan, "get_session_factory", lambda: lambda: db)
    monkeypatch.setattr(realign_scan, "die_first", lambda: None)
    monkeypatch.setattr("os.nice", lambda _n: 0)
    key, upload = str(scans[-1].id), str(capture.id)
    realign_scan.main(["--scan", key])
    assert applied == [False]
    realign_scan.main(["--scan", key, "--apply"])
    assert applied == [False, False]
    out = capsys.readouterr().out
    assert out.endswith(realign_scan.DONE + "\n")
    # The log is public, and an exact upload id opens the upload.
    assert key in out and upload not in out


@pytest.mark.parametrize("whose", [0, 1])
def test_a_link_made_before_the_path_was_checked_says_so(
    db: Session, monkeypatch: pytest.MonkeyPatch, whose: int
) -> None:
    from app.models.scene import PlaceLink
    from app.services import place_graph, scan_build

    head, scans = realign_place(db, 1)
    pending = scans[whose].id
    monkeypatch.setattr(scan_build, "path_pending", lambda _db, scan: scan.id == pending)
    plan = place_graph.Comparison(head.id, scans[1].id, [], {x.id: list(x.pose) for x in scans})
    plan.candidates = [
        place_graph.Candidate(scans[0].id, np.eye(4), (0.0685, 6.83), {"inliers": 9})
    ]
    place_graph.apply_plan(db, plan)
    db.commit()
    (row,) = db.scalars(select(PlaceLink).where(PlaceLink.scene_id == head.id))
    assert row.stats["pathPending"] is True and row.sigma_deg == 6.83
    # The first real pair: 14.1 cm wrong where the fit alone said 6.9.
    assert row.sigma_m == pytest.approx(0.211, abs=0.001)


@pytest.mark.parametrize(
    ("placed", "kind", "registration", "moves"),
    [
        (None, "tapo", "registered", True),
        (2, "tapo", "registered", False),
        (2, "tapo", "lost", True),
        (2, "phone", "registered", True),
        (0, "tapo", "registered", True),
    ],
)
def test_a_scan_fixed_cameras_may_stand_on_does_not_move(
    db: Session, placed: int | None, kind: str, registration: str, moves: bool
) -> None:
    """A camera's saved position doesn't follow a scan, so the scan waits for a person."""
    from app.models.scene import Calibration
    from app.services import place_graph

    head, (first, scan) = realign_place(db, 1)
    for x in (first, scan):
        x.scene_group, x.placement = first.id, "locked"
    if placed is not None:
        camera = Sensor(
            id=uuid.uuid4(),
            scene_id=head.id,
            name="Camera",
            kind=kind,
            simulated=False,
            calibration_version=1,
        )
        db.add(camera)
        db.flush()
        db.add(
            Calibration(
                sensor_id=camera.id,
                version=1,
                created_at=STARTED + timedelta(minutes=placed),
                data={"registration": registration},
            )
        )
    db.commit()
    plan = place_graph.Comparison(
        head.id, scan.id, [], {x.id: list(x.pose) for x in (first, scan)}, again=True
    )
    aside = np.eye(4)
    aside[0, 3] = 0.15
    plan.candidates = [place_graph.Candidate(first.id, aside, (0.02, 0.5), {"inliers": 50})]
    place_graph.apply_plan(db, plan)
    db.commit()
    assert scan.pose[0] == pytest.approx(0.15 if moves else 0.0)
    assert plan.held_by_cameras == (set() if moves else {scan.id})


def test_apply_plan_rechecks_under_the_lock(db: Session) -> None:
    from app.models.scene import PlaceLink
    from app.services import place_graph

    head, (gone, moved, kept, scan) = realign_place(db, 3)
    poses = {x.id: list(x.pose) for x in (gone, moved, kept, scan)}
    plan = place_graph.Comparison(head.id, scan.id, [], poses)
    plan.candidates = [
        place_graph.Candidate(x.id, np.eye(4), (0.01, 0.1), {"inliers": 50})
        for x in (gone, moved, kept)
    ]
    # Between the unlocked read and the write: one scan deleted, one moved.
    gone.deleted_at = datetime.now(tz=UTC)
    moved.pose = [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0]
    db.commit()
    place_graph.apply_plan(db, plan)
    db.commit()
    links = db.scalars(select(PlaceLink).where(PlaceLink.kind == "vision")).all()
    assert [(x.a_scan_id, x.b_scan_id) for x in links] == [(scan.id, kept.id)]


def test_relocalized_event_is_kept_for_the_phones_own_scan(client: TestClient, db: Session) -> None:
    from app.models.scene import SceneEvent

    mine = {**PHONE, "X-Hex-Phone-Instance": str(uuid.uuid4())}
    scan = uuid.uuid4()
    grant = client.post(ROOT + "/phone", headers=mine, json={"name": "Room", "scanId": str(scan)})
    place = grant.json()["sceneId"]
    url = f"{ROOT}/{place}/scans/{scan}/events"
    pose = [float(v) for v in np.eye(4).ravel(order="F")]
    body = {"type": "relocalized", "relocalizedAt": "2026-12-25T20:44:00Z", "cameraPose": pose}
    accepted = client.post(url, headers=mine, json=body)
    assert accepted.status_code == 202, accepted.text
    event = db.get(SceneEvent, uuid.UUID(accepted.json()["id"]))
    row = db.get(SceneScan, scan)
    assert event is not None and row is not None
    assert event.kind == "relocalized" and event.sensor_id == row.sensor_id
    assert event.payload == {
        "scanId": str(scan),
        "relocalizedAt": "2026-12-25T20:44:00+00:00",
        "cameraPose": pose,
    }
    assert event.time == datetime(2026, 12, 25, 20, 44, tzinfo=UTC)
    other = {**PHONE, "X-Hex-Phone-Instance": str(uuid.uuid4())}
    assert client.post(url, headers=other, json=body).status_code == 404
    assert client.post(url, headers=mine, json={**body, "cameraPose": pose[:15]}).status_code == 422
    assert client.post(url, headers=mine, json={**body, "type": "other"}).status_code == 422


def test_relocalized_event_calls_the_place_graph_under_the_lock(
    client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services import place_graph

    seen: list[tuple[uuid.UUID, datetime | None, list[float] | None]] = []
    monkeypatch.setattr(
        place_graph,
        "on_relocalized",
        lambda _db, scan, at, pose=None: seen.append((scan.id, at, pose)),
    )
    scan = uuid.uuid4()
    grant = client.post(ROOT + "/phone", headers=PHONE, json={"name": "Room", "scanId": str(scan)})
    pose = [float(v) for v in np.eye(4).ravel(order="F")]
    body = {"type": "relocalized", "relocalizedAt": "2026-12-25T20:44:00Z", "cameraPose": pose}
    url = f"{ROOT}/{grant.json()['sceneId']}/scans/{scan}/events"
    assert client.post(url, headers=PHONE, json=body).status_code == 202
    assert seen == [(scan, datetime(2026, 12, 25, 20, 44, tzinfo=UTC), pose)]


def test_focus_in_the_scans_own_frame_needs_no_conversion(client: TestClient, db: Session) -> None:
    place, scan, row = finished_build(client, db)
    row.pose = [1.0, 0.0, 2.0, 0.0, 0.0, 0.0, 1.0]
    db.commit()
    focus = {"center": [0.5, 0.2, 0.0], "radiusM": 0.8, "frame": "scan"}
    accepted = client.post(
        f"{ROOT}/{place}/scans/{scan}/improve",
        headers=PHONE,
        json={"option": "area", "focus": focus},
    )
    assert accepted.status_code == 202, accepted.text
    job = db.get(Job, uuid.UUID(accepted.json()["jobId"]))
    assert job is not None
    np.testing.assert_allclose(job.params["mesh"]["focus"]["center"], [0.5, 0.2, 0.0])


@pytest.mark.parametrize(
    "matrix_",
    [
        np.zeros((4, 4)),  # singular
        np.diag([-1.0, 1.0, 1.0, 1.0]),  # reflected: det -1
        np.diag([2.0, 2.0, 2.0, 1.0]),  # scaled, not rigid
        np.vstack([np.eye(4)[:3], [0.0, 0.0, 0.5, 1.0]]),  # last row not homogeneous
    ],
    ids=["singular", "reflected", "scaled", "projective"],
)
def test_a_camera_pose_that_is_not_rigid_is_refused(
    client: TestClient, matrix_: np.ndarray
) -> None:
    scan = uuid.uuid4()
    grant = client.post(ROOT + "/phone", headers=PHONE, json={"name": "Room", "scanId": str(scan)})
    url = f"{ROOT}/{grant.json()['sceneId']}/scans/{scan}/events"
    body = {
        "type": "relocalized",
        "relocalizedAt": "2026-12-25T20:44:00Z",
        "cameraPose": [float(v) for v in matrix_.ravel(order="F")],
    }
    assert client.post(url, headers=PHONE, json=body).status_code == 422
    # A rigid pose with float noise from the phone is accepted.
    turn = np.eye(4)
    turn[:3, :3] = [[0.0, -1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]]
    turn[:3, 3] = [1.0, 2.0, 0.5]
    body["cameraPose"] = [float(v) + 1e-7 for v in turn.ravel(order="F")]
    assert client.post(url, headers=PHONE, json=body).status_code == 202


@pytest.mark.parametrize(
    ("stopped", "metrics", "word"),
    [
        (0, {}, "Alignment failed"),
        (1, {}, "Alignment failed"),
        (2, {"modelPhase": "texture", "progress": {"done": 0, "total": 1}}, "Texturing failed"),
    ],
    ids=["normalize", "pose", "texture"],
)
def test_a_cancelled_build_names_the_step_it_stopped_in(
    db: Session, stopped: int, metrics: dict[str, Any], word: str
) -> None:
    capture = Capture(slug=f"hex-{uuid.uuid4()}", name="Room", kind=CaptureKind.VIDEO)
    db.add(capture)
    db.flush()
    job = Job(
        capture_id=capture.id, recipe="photo-mesh", recipe_version="1", status=RunStatus.CANCELLED
    )
    db.add(job)
    db.flush()
    stages = [("normalize", "phone_frames"), ("pose", "colmap"), ("mesh", "textured_mesh_lods")]
    for i, (stage, impl) in enumerate(stages):
        status = (
            RunStatus.COMPLETE
            if i < stopped
            else RunStatus.CANCELLED
            if i == stopped
            else RunStatus.NOT_STARTED
        )
        db.add(
            JobStep(
                job_id=job.id,
                stage_id=stage,
                ordinal=i,
                impl=impl,
                status=status,
                metrics=metrics if i == stopped else {},
            )
        )
    db.commit()
    shown = scan_progress.job_progress(db, job)
    assert (shown.step, shown.error) == ("failed", word)


def test_a_scan_moved_during_compare_drops_its_candidate(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another scan moves and commits after compare's history cutoff, before it reads the
    poses: compare sees the new pose with the old keyframes. apply_plan must refuse it."""
    from app.models.scene import PlaceLink
    from app.services import place_graph
    from app.services.relocalize import Fit

    head, (other, scan) = realign_place(db, 1)
    factory = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
    reads = place_graph.place_scans

    def move_then_read(session: Session, place: uuid.UUID, **kwargs: Any) -> list[SceneScan]:
        with factory() as mover:
            locked = mover.get(Scene, place, with_for_update=True)
            row = mover.get(SceneScan, other.id)
            assert locked is not None and row is not None
            later = datetime.now(tz=UTC) + timedelta(seconds=1)
            pose = [10.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0]
            element = s.ElementCreate(
                id=f"kf:{row.sensor_id}:1",
                class_name="keyframe",
                layer="photo",
                pose=pose,
                bounds=[9, -1, -1, 11, 1, 1],
                provenance="observed",
                evidence_refs=[str(row.sensor_id)],
            )
            append(mover, locked, s.RevisionCreate(op="upsert", element=element), later)
            row.pose = pose
            mover.commit()
        return reads(session, place, **kwargs)

    monkeypatch.setattr(place_graph, "place_scans", move_then_read)
    monkeypatch.setattr(
        place_graph, "scan_views", lambda _db, _p, chosen, *_: {x.id: [object()] for x in chosen}
    )
    monkeypatch.setattr(place_graph, "vocabulary", lambda _v: (None, None))
    monkeypatch.setattr(place_graph, "describe", lambda *_: np.ones(1))
    fit = Fit(np.eye(4), {"rmsM": 0.01, "spreadM": 1.0, "inliers": 900, "fraction": 0.8})
    monkeypatch.setattr(place_graph, "solve", lambda *_: fit)
    # A fresh session, as Stop's background re-align has: nothing cached.
    with factory() as reader:
        plan = place_graph.compare(reader, head.id, scan.id)
    monkeypatch.setattr(place_graph, "place_scans", reads)
    assert plan.candidates
    place_graph.apply_plan(db, plan)
    db.commit()
    assert not db.scalars(select(PlaceLink).where(PlaceLink.kind == "vision")).all()


def send_part(client: TestClient, base: str, file_id: str) -> None:
    storage = client.app.dependency_overrides[get_storage]()  # type: ignore[attr-defined]
    window = client.post(
        f"{base}/files/{file_id}/parts", headers=PHONE, json={"firstPartNumber": 1, "count": 1}
    ).json()
    storage._client.upload_part(
        Bucket=storage.bucket,
        Key=window["storageKey"],
        UploadId=window["uploadId"],
        PartNumber=1,
        Body=b"x",
    )


def test_a_bundle_that_sent_nothing_starts_over_with_small_parts(client: TestClient) -> None:
    _, scan = stopped_scan(client)
    capture = client.put(
        f"/api/v1/captures/bundles/{scan}", headers=PHONE, json={"name": "Room", "kind": "video"}
    ).json()
    base = f"/api/v1/captures/{capture['id']}"
    body = dict(
        filename="capture.hexcap",
        contentType="application/x-hex-capture",
        bytes=645_087_744,
        partSize=16 << 20,
    )

    def register() -> dict[str, Any]:
        response = client.put(base + "/bundle-upload", headers=PHONE, json=body)
        assert response.status_code == 200, response.text
        return dict(response.json())

    first, again = register(), register()
    assert again["id"] == first["id"] and again["bytes"] == first["bytes"]
    assert again["uploadId"] != first["uploadId"]
    window = client.post(
        f"{base}/files/{first['id']}/parts", headers=PHONE, json={"firstPartNumber": 1}
    ).json()
    assert (window["partSize"], window["partsTotal"]) == (5 << 20, 124)
    # Small already: a further retry keeps the upload, with or without parts.
    assert register()["uploadId"] == again["uploadId"]


@pytest.mark.parametrize("requested", [None, 8, 16])
def test_phone_part_size_and_confirmed_reports(client: TestClient, requested: int | None) -> None:
    place, scan = stopped_scan(client)
    capture = client.put(
        f"/api/v1/captures/bundles/{scan}",
        headers=PHONE,
        json={"name": "Room", "kind": "video"},
    ).json()
    base = f"/api/v1/captures/{capture['id']}"
    size = (requested or 8) << 20
    body: dict[str, Any] = dict(
        filename="capture.hexcap", contentType="application/x-hex-capture", bytes=size * 100
    )
    if requested:
        body["partSize"] = size
    file = client.put(base + "/bundle-upload", headers=PHONE, json=body).json()
    # Upgrading the app must not shift part boundaries on an existing multipart.
    if requested == 16:
        send_part(client, base, file["id"])
    body["partSize"] = 16 << 20
    client.put(base + "/bundle-upload", headers=PHONE, json=body).raise_for_status()
    url = f"{ROOT}/{place}/scans/{scan}/upload-progress"
    client.post(url, headers=PHONE, json={"fraction": 0.1}).raise_for_status()
    window = client.post(
        base + f"/files/{file['id']}/parts", headers=PHONE, json={"firstPartNumber": 37}
    ).json()
    assert window["partSize"] == size
    assert progress(client, place, scan)["fraction"] == 0.1
    sample = {"fraction": 0.42, "confirmedBytes": size * 42, "bytesPerSecond": 6_100_000}
    client.post(url, headers=PHONE, json=sample).raise_for_status()
    client.post(url, headers=PHONE, json={**sample, "confirmedBytes": size}).raise_for_status()
    result = progress(client, place, scan)
    assert result["totalBytes"] == size * 100
    assert sample.items() <= result.items()
    assert client.post(url, headers=PHONE, json={**sample, "confirmedBytes": -1}).status_code == 422
