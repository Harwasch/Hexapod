"""The timeline's bulk reads: a stretch of history, and many mesh chunks, each in one answer."""

from __future__ import annotations

import base64
import struct
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.base import utcnow
from app.models.scene import SceneScan, Sensor
from app.services import scene_history

ROOT = "/api/v1/scenes"
POSE = [0, 0, 0, 0, 0, 0, 1]


def add_phone(db: Session, scene_id: str) -> str:
    sensor = Sensor(id=uuid4(), scene_id=UUID(scene_id), kind="phone", name="P", simulated=False)
    db.add(sensor)
    db.flush()
    db.add(
        SceneScan(
            id=uuid4(),
            scene_id=UUID(scene_id),
            sensor_id=sensor.id,
            started_at=utcnow(),
            result="new",
        )
    )
    db.commit()
    return str(sensor.id)


def chunk(
    client: TestClient, path: str, key: str, content: bytes, expected: int = 0
) -> dict[str, Any]:
    response = client.post(
        path + "/versions",
        json={
            "op": "upsert",
            "expectedVersion": expected,
            "previewBase64": base64.b64encode(content).decode(),
            "element": {
                "id": key,
                "class": "chunk",
                "layer": "mesh",
                "pose": POSE,
                "bounds": [0] * 6,
                "evidenceRefs": [],
                "provenance": "observed",
            },
        },
    )
    assert response.status_code == 200, response.text
    row: dict[str, Any] = response.json()
    return row


def frames(data: bytes) -> dict[int, bytes]:
    out, at = {}, 0
    while at < len(data):
        version, size = struct.unpack_from("<II", data, at)
        out[version] = data[at + 8 : at + 8 + size]
        at += 8 + size
    return out


def visible(rows: list[dict[str, Any]], at: datetime) -> set[tuple[str, int]]:
    return {
        (r["id"], r["version"])
        for r in rows
        if datetime.fromisoformat(r["createdAt"]) <= at
        and (r["supersededAt"] is None or at < datetime.fromisoformat(r["supersededAt"]))
    }


def test_one_answer_matches_a_snapshot_at_every_instant(
    client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    scene_id = client.post(ROOT, json={"name": "Room"}).json()["id"]
    path = f"{ROOT}/{scene_id}"
    phone = add_phone(db, scene_id)
    rows: list[dict[str, Any]] = []
    for n in range(9):
        before = rows[n - 3]["version"] if n >= 3 else 0
        rows.append(chunk(client, path, f"mesh:{phone}:{n % 3}", bytes([n]), before))
    client.post(path + "/versions", json={"op": "remove", "id": f"mesh:{phone}:1"})
    instants = [datetime.fromisoformat(row["createdAt"]) for row in rows]

    whole = client.get(path + "/history", params={"at": rows[4]["createdAt"]}).json()
    assert whole["start"] is None
    for at in [*instants, datetime.fromisoformat(whole["end"])]:
        elements = client.get(path + "/snapshot", params={"at": at.isoformat()}).json()["elements"]
        assert visible(whole["elements"], at) == {(e["id"], e["version"]) for e in elements}
    assert [s["id"] for s in whole["sensors"]] == [phone]

    # A long history answers with the stretch around the instant, and says where it ends.
    read = scene_history.element_history
    monkeypatch.setattr("app.api.v1.scenes.element_history", lambda *args: read(*args, limit=2))
    part = client.get(path + "/history", params={"at": rows[4]["createdAt"]}).json()
    start, end = (datetime.fromisoformat(part[key]) for key in ("start", "end"))
    assert start == instants[2]
    assert instants[6] < end < instants[7]
    assert len(part["elements"]) < len(whole["elements"])
    for at in [start, *instants[2:7], end]:
        assert visible(part["elements"], at) == visible(whole["elements"], at)
    # The next stretch starts where this one stopped, so playback always moves on.
    after = end + timedelta(microseconds=1)
    onward = client.get(path + "/history", params={"at": after.isoformat()}).json()
    assert datetime.fromisoformat(onward["end"]) > end


def test_sensors_carry_every_calibration(client: TestClient) -> None:
    scene_id = client.post(ROOT, json={"name": "Room"}).json()["id"]
    path = f"{ROOT}/{scene_id}"
    sid = client.post(path + "/sensors", json={"kind": "camera", "name": "East"}).json()["id"]
    cal = {"intrinsics": [1, 1, 1, 1], "pose": POSE, "method": "fixture", "quality": 1}
    for _ in range(2):
        client.put(f"{path}/sensors/{sid}/calibration", json=cal)
    [sensor] = client.get(path + "/history", params={"at": utcnow().isoformat()}).json()["sensors"]
    assert [c["version"] for c in sensor["calibrations"]] == [1, 2]
    assert sensor["calibration"]["version"] == 2
    assert sensor["retiredAt"] is None


def test_chunks_come_together_and_only_when_visible(
    client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    scene_id = client.post(ROOT, json={"name": "Room"}).json()["id"]
    path = f"{ROOT}/{scene_id}"
    first, second = add_phone(db, scene_id), add_phone(db, scene_id)
    a = chunk(client, path, f"mesh:{first}:1", b"one")["version"]
    b = chunk(client, path, f"mesh:{first}:2", b"four")["version"]
    c = chunk(client, path, f"mesh:{second}:1", b"other")["version"]
    photo = chunk(client, path, f"kf:{first}:1", b"photo")["version"]
    params = {"versions": [c, a, b, photo, 999]}
    got = client.get(path + "/chunks", params=params)
    assert got.headers["cache-control"] == "private, no-store"
    assert frames(got.content) == {a: b"one", b: b"four", c: b"other"}

    scan = db.query(SceneScan).filter(SceneScan.sensor_id == UUID(second)).one()
    scan.deleted_at = utcnow()
    db.commit()
    assert frames(client.get(path + "/chunks", params=params).content).keys() == {a, b}

    # Past the size limit the rest are left out; the first always comes.
    monkeypatch.setattr("app.api.v1.scenes.CHUNKS_BYTES", 2)
    assert frames(client.get(path + "/chunks", params=params).content) == {a: b"one"}
    assert client.get(path + "/chunks", params={"versions": list(range(129))}).status_code == 422
