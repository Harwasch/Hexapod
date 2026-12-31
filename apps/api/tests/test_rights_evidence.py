"""The same recording can contribute a frame, a camera pose and a Draw picture."""

import io
import json
from datetime import timedelta
from uuid import UUID, uuid4
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Capture, Job
from app.models.base import utcnow
from app.models.draw import DrawView
from app.models.privacy import DataExport
from app.models.scene import PhotoPose, Scene, SceneScan, Sensor
from app.services import data_export, draw, place_retention
from app.services.errors import ConflictError
from app.storage import S3Storage
from tests.test_organizations import login
from tests.test_privacy import P, home
from tests.test_privacy import rights as rights
from tests.test_privacy import settings as settings
from tests.test_rights_deletion import Fake
from tests.test_scan_mesh import mesh_place


def source(db: Session, owner: UUID) -> tuple[Scene, SceneScan, Capture, Job]:
    place, scan, capture = mesh_place(db)
    place.owner_id = capture.owner_id = owner
    job = Job(capture_id=capture.id, recipe="example", recipe_version="1")
    db.add(job)
    db.flush()
    return place, scan, capture, job


def picture(
    db: Session, storage: S3Storage, place: Scene, sensor: UUID, content: bytes
) -> DrawView:
    row = DrawView(
        scene_id=place.id,
        idempotency_key=uuid4(),
        camera={"zoom": 2},
        request={"model": "atlas", "internal": "worker only"},
        created_at=utcnow(),
        deadline=utcnow(),
        reserved_micros=1,
        skipped=[],
        source_sensor_ids=[sensor],
        status="done",
        real_photo_offset_ms=0,
    )
    db.add(row)
    db.flush()
    for kind in ("picture", "real-photo"):
        storage.put_object(draw.key(row, kind), content + kind.encode(), "image/jpeg")
    return row


def camera(job: Job, capture: Capture, scan: SceneScan, stamp: int) -> PhotoPose:
    return PhotoPose(
        job_id=job.id,
        capture_id=capture.id,
        frame_us=stamp,
        frame_index=1,
        device_ms=10,
        element_id=f"kf:{scan.sensor_id}:1",
        first=True,
        status="registered",
        pose=[1.0],
        lens={"fx": 2},
        delta=[0.5],
    )


def test_draw_and_poses(
    rights: TestClient, settings: Settings, db: Session, storage: S3Storage
) -> None:
    h = login(rights, "artist")
    org = home(rights, h)
    other = home(rights, login(rights, "different"))
    place, scan, capture, job = source(db, org)
    foreign, away, outside, second = source(db, other)
    assert scan.sensor_id and away.sensor_id
    sensor = Sensor(scene_id=place.id, name="Removed", kind="phone", simulated=False)
    retired = Sensor(scene_id=place.id, name="Retired", kind="phone", simulated=False, retired=True)
    db.add_all([sensor, retired])
    db.flush()
    db.add(SceneScan(scene_id=place.id, sensor_id=sensor.id, deleted_at=utcnow()))
    good = picture(db, storage, place, scan.sensor_id, b"visible ")
    picture(db, storage, foreign, away.sensor_id, b"excluded ")
    picture(db, storage, place, away.sensor_id, b"excluded ")
    picture(db, storage, place, sensor.id, b"excluded ")
    picture(db, storage, place, retired.id, b"excluded ")
    hidden = picture(db, storage, place, scan.sensor_id, b"excluded ")
    hidden.request = {"hidden_sensor_id": str(sensor.id)}
    skipped = picture(db, storage, place, scan.sensor_id, b"excluded ")
    skipped.skipped = [{"sensor_id": str(sensor.id)}]
    db.add_all(
        [
            camera(job, capture, scan, 1),
            camera(job, capture, away, 2),
            camera(second, capture, scan, 3),
            camera(job, outside, scan, 4),
            camera(second, outside, away, 5),
        ]
    )
    db.commit()
    assert rights.post(P, headers=h, json={"type": "export"}).is_success
    assert data_export.work(db, settings, [storage])
    record = db.scalars(select(DataExport)).one()
    assert record.state == "Ready"
    with ZipFile(
        io.BytesIO(storage.get_object(data_export.prefix(record) + str(record.parts[0]) + ".zip"))
    ) as z:
        assert z.read(draw.key(good, "picture")) == b"visible picture"
        assert z.read(draw.key(good, "real-photo")) == b"visible real-photo"
        assert json.loads(z.read(f"places/{place.id}/draw/{good.id}/view.json"))["camera"] == {
            "zoom": 2
        }
        poses = json.loads(z.read(f"captures/{capture.id}/photo-poses.json"))
        assert [p["frameUs"] for p in poses] == [1]
        assert poses[0]["lens"] == {"fx": 2} and poses[0]["jobId"] == str(job.id)
        content = b"".join(z.read(key) for key in z.namelist())
        assert b"excluded" not in content and b"worker only" not in content
        assert (
            str(outside.id).encode() not in content and str(away.sensor_id).encode() not in content
        )


def test_draw_purge(
    rights: TestClient, settings: Settings, db: Session, storage: S3Storage
) -> None:
    h = login(rights, "artist")
    org = home(rights, h)
    other = home(rights, login(rights, "different"))
    place, scan, capture, job = source(db, org)
    foreign, away, outside, second = source(db, other)
    assert scan.sensor_id and away.sensor_id
    good = picture(db, storage, place, scan.sensor_id, b"erase ")
    keep = picture(db, storage, foreign, away.sensor_id, b"keep ")
    db.add_all([camera(job, capture, scan, 1), camera(second, outside, away, 2)])
    db.commit()
    gone_id, keep_id, job_id = good.id, keep.id, job.id
    assert rights.post(P, headers=h, json={"type": "delete"}).is_success
    place_retention.purge(
        db,
        utcnow() + timedelta(days=8),
        write=True,
        stores=[storage],
        settings=settings,
        eraser=Fake(),
    )
    db.commit()
    db.expire_all()
    assert db.get(DrawView, gone_id) is None
    assert db.get(DrawView, keep_id) is not None
    assert not db.scalar(select(PhotoPose).where(PhotoPose.job_id == job_id))
    assert db.scalars(select(PhotoPose)).one().capture_id == outside.id
    assert {entry.key for entry in storage.list_objects("").objects} == {
        draw.key(keep, kind) for kind in ("picture", "real-photo")
    }


@pytest.mark.parametrize("changed", ["capture", "job", "pose"])
def test_recheck_before_erasure(
    rights: TestClient, settings: Settings, db: Session, storage: S3Storage, changed: str
) -> None:
    h = login(rights, "artist")
    org = home(rights, h)
    other = home(rights, login(rights, "different"))
    place, scan, capture, job = source(db, org)
    _, away, outside, second = source(db, other)
    assert scan.sensor_id
    good = picture(db, storage, place, scan.sensor_id, b"original ")
    key = draw.key(good, "picture")
    db.commit()
    assert rights.post(P, headers=h, json={"type": "delete"}).is_success
    if changed == "capture":
        capture.owner_id = other
    elif changed == "job":
        db.add(camera(second, capture, scan, 1))
    else:
        db.add(camera(job, outside, away, 1))
    db.commit()
    result = place_retention.purge(
        db,
        utcnow() + timedelta(days=8),
        write=True,
        stores=[storage],
        settings=settings,
        eraser=Fake(),
    )
    assert result["failedPlaces"] == 1
    db.rollback()
    assert storage.head_object(key) and db.get(Capture, outside.id)


def test_source_visibility(
    rights: TestClient, db: Session, storage: S3Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Even if a queued export already listed the place, recheck just before each read."""
    from pathlib import Path

    from app.services import scene_history

    org = home(rights, login(rights, "artist"))
    other = home(rights, login(rights, "other"))
    place, scan, capture, job = source(db, org)
    assert scan.sensor_id
    view = picture(db, storage, place, scan.sensor_id, b"visible ")
    db.add(camera(job, capture, scan, 1))
    db.commit()
    names: list[str] = []

    def collect(key: UUID, path: Path) -> None:
        with ZipFile(path) as archive:
            names.extend(n for n in archive.namelist() if n != "manifest.json")

    def read(owner: UUID) -> list[str]:
        names.clear()
        with data_export.Parts(4096, {}, collect) as writer:
            data_export.drawings(db, storage, writer, owner, place.id)
            data_export.cameras(db, writer, owner, capture.id)
        return names

    assert len(read(org)) == 4
    assert not read(other)
    place.deleted_at = utcnow()
    db.flush()
    assert not read(org)
    place.deleted_at = None
    scan.result = "unregistered"
    db.flush()
    assert not read(org)
    scan.result = "new"
    scan.deleted_at = utcnow()
    db.flush()
    with monkeypatch.context() as patch:
        patch.setattr(scene_history, "hidden_publishers", lambda *args, **kw: set())
        assert not read(org)
    scan.deleted_at = None
    view.source_sensor_ids = []
    db.flush()
    assert all("/draw/" not in path for path in read(org))
    view.source_sensor_ids = [scan.sensor_id]
    view.status = "failed"
    db.flush()
    assert not any(name.endswith(("picture", "real-photo")) for name in read(org))
    view.status = "done"
    view.real_photo_offset_ms = None
    db.flush()
    assert not any(name.endswith("real-photo") for name in read(org))


def test_unlinked_pose_erasure(
    rights: TestClient, settings: Settings, db: Session, storage: S3Storage
) -> None:
    from app.services import full_delete

    h = login(rights, "artist")
    org = home(rights, h)
    other = home(rights, login(rights, "different"))
    _, scan, capture, _ = source(db, other)
    local = Capture(owner_id=org, slug=uuid4().hex, name="Unlinked", kind=capture.kind)
    db.add(local)
    db.flush()
    job = Job(capture_id=local.id, recipe="example", recipe_version="1")
    db.add(job)
    db.flush()
    db.add(camera(job, capture, scan, 5))
    db.commit()
    assert rights.post(P, headers=h, json={"type": "delete"}).is_success
    with pytest.raises(ConflictError):
        full_delete.finish_accounts(
            db, utcnow() + timedelta(days=8), stores=[storage], settings=settings, eraser=Fake()
        )
    db.rollback()
    assert db.scalar(select(PhotoPose)) and db.get(Capture, capture.id)


def test_draw_choice(
    rights: TestClient,
    settings: Settings,
    db: Session,
    storage: S3Storage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services import live_wake
    from app.storage import get_storage
    from tests.test_draw import payload
    from tests.test_draw_organizations import room
    from tests.test_organizations import V

    monkeypatch.setattr(live_wake.WAKER, "nudge", lambda _: None)
    rights.app.dependency_overrides[get_storage] = lambda: storage  # type: ignore[attr-defined]
    head, scan, _ = mesh_place(db)
    worker = room(rights)
    founder = login(rights, "founder")
    customer = login(rights, "customer")
    url = f"{V}/scenes/{head.id}/draw"

    def offered() -> list[str]:
        return list(rights.get(url + "/status", headers=founder).json()["models"])

    settings.data_export = False
    assert offered() == ["atlas"]
    settings.data_export = True
    assert offered() == []
    assert "drawProvider" not in rights.get(P, headers=founder).json()
    decision = {"type": "drawProvider", "version": "first", "enabled": True}
    assert rights.post(P, headers=founder, json=decision).status_code == 409
    settings.draw_provider_version = "first"
    assert "drawProvider" not in rights.get(P, headers=customer).json()
    assert rights.post(P, headers=customer, json=decision).status_code == 403
    assert rights.post(
        P, headers=founder, json={"type": "provider", "version": "2", "enabled": True}
    ).is_success
    assert rights.get(P, headers=founder).json()["drawProvider"] == {
        "name": "World Labs",
        "enabled": False,
    }
    assert offered() == []
    value = payload(automatic=True)
    assert rights.post(url, headers=founder, json=value).status_code == 403
    assert rights.post(P, headers=founder, json=decision).is_success
    assert rights.get(P, headers=founder).json()["drawProvider"]["enabled"]
    assert offered() == ["atlas"]
    response = rights.post(url, headers=founder, json=value)
    assert response.status_code == 202
    key = response.json()["id"]
    assert rights.post(url, headers=founder, json=value).json()["id"] == key
    settings.draw_provider_version = "new"
    assert rights.post(url + "/claim", headers=worker).json() is None
    settings.draw_provider_version = "first"
    lease = rights.post(url + "/claim", headers=worker).json()["lease"]
    progress = url + "/jobs/" + key + "/progress"
    assert rights.post(
        progress, headers=worker, json={"lease": lease, "stage": "preparing"}
    ).is_success
    body = dict(
        lease=lease,
        stage="drawing",
        estimateUsd=0.04,
        sourceSensorIds=[str(scan.sensor_id)],
        atlasFrames=2,
    )
    assert rights.post(P, headers=founder, json=decision | {"enabled": False}).is_success
    assert rights.post(progress, headers=worker, json=body).status_code == 403
    assert rights.post(P, headers=founder, json=decision).is_success
    assert rights.post(progress, headers=worker, json=body).status_code == 403
    assert rights.post(url + "/jobs/" + key + "/cancel", headers=founder).is_success
    key = rights.post(url, headers=founder, json=payload()).json()["id"]
    lease = rights.post(url + "/claim", headers=worker).json()["lease"]
    progress = url + "/jobs/" + key + "/progress"
    assert rights.post(
        progress, headers=worker, json={"lease": lease, "stage": "preparing"}
    ).is_success
    assert rights.post(progress, headers=worker, json=body | {"lease": lease}).is_success


def test_draw_worker(rights: TestClient, db: Session, settings: Settings) -> None:
    from app.models.account import Membership, Person
    from app.models.privacy import Consent
    from app.services import consents
    from tests.test_organizations import profile

    h = login(rights, "a")
    org = home(rights, h)
    person = UUID(profile(rights, h)["id"])
    member = db.get_one(Membership, (org, person))
    settings.draw_provider_version = "current"
    choice = Consent(person_id=person, document="World Labs", version="current", surface="web")
    place = Scene(name="One", owner_id=org)
    other = Scene(name="Other", owner_id=home(rights, login(rights, "b")))
    db.add_all([choice, place, other])
    db.flush()

    def allowed() -> bool:
        db.flush()
        return consents.draw_allowed(
            db, settings, place.id, {"model": "atlas", "draw_consent": str(choice.id)}
        )

    assert allowed()
    assert not consents.draw_allowed(db, settings, place.id, {"model": "atlas"})
    assert not consents.draw_allowed(
        db, settings, other.id, {"model": "atlas", "draw_consent": str(choice.id)}
    )
    assert consents.draw_allowed(db, settings, other.id, {"model": "worldverse"})
    settings.draw_provider_version = choice.version = ""
    assert not allowed()
    settings.draw_provider_version = choice.version = "current"
    choice.document = "Anthropic"
    assert not allowed()
    choice.document = "World Labs"
    member.role = "viewer"
    assert not allowed()
    member.role = "owner"
    db.get_one(Person, person).deleted_at = utcnow()
    assert not allowed()
    settings.data_export = False
    assert consents.draw_allowed(db, settings, place.id, {"model": "atlas"})
    db.rollback()
