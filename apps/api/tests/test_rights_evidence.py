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
    assert db.get(DrawView, gone_id) is None and db.get(DrawView, keep_id)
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
    with pytest.raises(ConflictError):
        place_retention.purge(
            db,
            utcnow() + timedelta(days=8),
            write=True,
            stores=[storage],
            settings=settings,
            eraser=Fake(),
        )
    db.rollback()
    assert storage.head_object(key) and db.get(Capture, outside.id)
