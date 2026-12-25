"""The /scene app's reads cost the same number of statements however many places, visits
and sensors there are. Each statement is a round trip to Neon in production."""

from __future__ import annotations

import base64
import io
import struct
from datetime import timedelta
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.models import Capture, Job
from app.models.base import utcnow
from app.models.enums import CaptureKind, RunStatus
from app.models.scene import Calibration, SceneScan, Sensor
from tests.test_query_counts import counting

ROOT = "/api/v1/scenes"
IDENTITY = [0, 0, 0, 0, 0, 0, 1]


def keyframe() -> str:
    jpeg = io.BytesIO()
    Image.new("RGB", (64, 48), (90, 120, 30)).save(jpeg, "JPEG")
    head = struct.pack("<4sHH4f", b"T2KF", 8, 6, 0.72, 1.28, 0.5, 0.5)
    return base64.b64encode(head + struct.pack("<H", 3000) * 48 + jpeg.getvalue()).decode()


def place(client: TestClient, db: Session, name: str, visits: int) -> str:
    """A place with `visits` stopped visits, each its own calibrated phone, and a cover."""
    scene_id = client.post(ROOT, json={"name": name}).json()["id"]
    now = utcnow()
    sensors = []
    for n in range(visits):
        sensor = Sensor(
            id=uuid4(),
            scene_id=UUID(scene_id),
            kind="phone",
            name=f"Phone {n}",
            simulated=False,
            registered_at=now - timedelta(hours=visits - n),
            calibration_version=1,
        )
        db.add(sensor)
        db.flush()
        db.add(
            Calibration(
                sensor_id=sensor.id,
                version=1,
                created_at=now - timedelta(hours=visits - n),
                data={"intrinsics": [1, 1, 1, 1], "pose": IDENTITY, "method": "f", "quality": 1},
            )
        )
        scan = SceneScan(
            id=uuid4(),
            scene_id=UUID(scene_id),
            sensor_id=sensor.id,
            started_at=now - timedelta(hours=visits - n),
            stopped_at=now - timedelta(hours=visits - n, minutes=-5),
            result="new" if n == 0 else "matched",
            quality="fast",
        )
        db.add(scan)
        sensors.append(str(sensor.id))
    db.commit()
    element = f"kf:{sensors[0]}:1798000000000"
    response = client.post(
        f"{ROOT}/{scene_id}/versions",
        json={
            "op": "upsert",
            "expectedVersion": 0,
            "previewBase64": keyframe(),
            "element": {
                "id": element,
                "class": "keyframe",
                "layer": "photo",
                "pose": IDENTITY,
                "bounds": [0, 0, 0, 1, 1, 1],
                "provenance": "observed",
                "evidenceRefs": [element],
            },
        },
    )
    assert response.status_code == 200, response.text
    return str(scene_id)


def upgrading(db: Session, scene_id: str) -> None:
    """The newest visit has a paid rebuild queued, as `scan_build.upgrade` leaves it."""
    capture = Capture(name="upgrade", slug=f"upgrade-{uuid4().hex[:8]}", kind=CaptureKind.VIDEO)
    db.add(capture)
    db.flush()
    job = Job(capture_id=capture.id, recipe="r", recipe_version="1", status=RunStatus.NOT_STARTED)
    db.add(job)
    db.flush()
    scan = (
        db.query(SceneScan)
        .filter(SceneScan.scene_id == UUID(scene_id))
        .order_by(SceneScan.started_at.desc())
        .first()
    )
    assert scan is not None
    scan.upgrade_quality, scan.upgrade_job_id = "high", job.id
    db.commit()


def test_the_place_list_does_not_query_per_place(
    client: TestClient, db: Session, engine: Engine
) -> None:
    first = place(client, db, "First", 2)
    upgrading(db, first)
    db.expunge_all()
    with counting(engine) as few:
        listed = client.get(ROOT).json()
    assert [row["visitCount"] for row in listed] == [2]
    assert listed[0]["upgradeQuality"] == "high" and listed[0]["thumbnailVersion"]

    for n in range(4):
        upgrading(db, place(client, db, f"Place {n}", 3))
    db.expunge_all()
    with counting(engine) as many:
        listed = client.get(ROOT).json()
    assert len(listed) == 5 and all(row["upgradeQuality"] == "high" for row in listed)
    assert all(row["thumbnailVersion"] and row["scanId"] for row in listed)
    assert len(many) == len(few), many


def test_a_snapshot_does_not_query_per_sensor(
    client: TestClient, db: Session, engine: Engine
) -> None:
    small, large = place(client, db, "Small", 1), place(client, db, "Large", 6)
    db.expunge_all()
    with counting(engine) as few:
        read = client.get(f"{ROOT}/{small}/snapshot").json()
    assert len(read["sensors"]) == 1 and read["sensors"][0]["calibration"]["version"] == 1
    db.expunge_all()
    with counting(engine) as many:
        read = client.get(f"{ROOT}/{large}/snapshot").json()
    assert len(read["sensors"]) == 6
    assert all(sensor["calibration"]["version"] == 1 for sensor in read["sensors"])
    assert len(many) == len(few), many
