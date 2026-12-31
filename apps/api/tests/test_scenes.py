import secrets
from typing import Any
from uuid import UUID, uuid4

import jwt
from fastapi.testclient import TestClient
from livekit import api
from pytest import MonkeyPatch
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.scene import (
    Calibration,
    Element,
    Revision,
    Scene,
    SceneEvent,
    ScenePreview,
    SceneScan,
    Sensor,
)
from app.models.scene_library import LibraryEntry


def test_scene_history(client: TestClient) -> None:
    root = "/api/v1/scenes"
    scene = client.post(root, json={"name": "Studio"}).json()
    path = root + "/" + scene["id"]
    assert client.get("/v1/scenes").json() == [scene]
    assert client.get(path).json() == scene
    spec = {"kind": "camera", "name": "East"}
    sid = client.post(path + "/sensors", json=spec).json()["id"]
    sensor = path + "/sensors/" + sid
    assert client.put(sensor, json={**spec, "name": "West"}).json()["name"] == "West"
    pose = [0, 0, 0, 0, 0, 0, 1]
    cal = {"intrinsics": [1, 1, 1, 1], "pose": pose, "method": "fixture", "quality": 1}
    for n in (1, 2):
        assert client.put(sensor + "/calibration", json=cal).json()["version"] == n
    assert len(client.get(sensor + "/calibration").json()) == 2
    assert client.get(sensor).json()["calibration"]["version"] == 2
    element = {
        "id": "a",
        "class": "chair",
        "layer": "big",
        "pose": pose,
        "bounds": [0] * 6,
        "evidenceRefs": ["frame"],
        "provenance": "observed",
    }

    def write(**kw: Any) -> Any:
        return client.post(path + "/versions", json=kw).json()

    first = write(op="upsert", element=element)
    second = write(op="upsert", element={**element, "provenance": "inferred"})
    write(
        op="event",
        event={
            "time": second["createdAt"],
            "sensorId": sid,
            "kind": "move",
            "elementRefs": ["a"],
            "payload": {},
        },
    )
    assert (
        client.get(path + "/elements", params={"at": first["createdAt"]}).json()[0]["provenance"]
        == "observed"
    )
    assert client.get(path + "/events", params={"at": first["createdAt"]}).json() == []
    snapshot = client.get(path + "/snapshot").json()
    assert snapshot["scene"]["version"] == 3
    assert snapshot["events"][0]["kind"] == "move"
    assert snapshot["elements"][0]["provenance"] == "inferred"
    write(op="remove", id="a")
    assert client.get(path + "/elements").json() == []
    assert len(client.get(path + "/versions").json()) == 4
    assert client.delete(sensor).status_code == 204
    assert client.get(sensor).status_code == 404
    assert client.get(path + "/sensors").json() == []


def test_grants(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    settings = get_settings()
    secret = secrets.token_hex(32)
    monkeypatch.setattr(settings, "livekit_api_secret", secret)
    monkeypatch.setattr(settings, "livekit_api_key", secrets.token_hex(8))
    monkeypatch.setattr(settings, "livekit_url", "ws://localhost")
    root = "/api/v1/scenes"
    scan = str(uuid4())
    grant = client.post(root + "/phone", json={"name": "Test", "scanId": scan}).json()
    path = root + "/" + grant["sceneId"] + "/token"
    sid = grant["identity"].split(":")[1]
    for role in ("viewer", "worker", "sensor"):
        data = client.post(path, json={"role": role, "sensorId": sid}).json()
        claims = jwt.decode(data["token"], secret, algorithms=["HS256"])
        assert claims["video"]["room"] == "scene-" + grant["sceneId"]
        assert claims["video"]["canPublish"] == (role == "sensor")
        assert claims["sub"].startswith(role + ":")
    assert client.post(path, json={"role": "sensor", "sensorId": str(uuid4())}).status_code == 404
    result = client.put("/api/v1/captures/bundles/" + scan, json={"name": "Test", "kind": "video"})
    assert (
        client.get(root, params={"captureId": result.json()["id"]}).json()[0]["id"]
        == grant["sceneId"]
    )
    monkeypatch.setattr(settings, "api_write_token", secrets.token_hex())
    assert client.post(path, json={"role": "worker"}).status_code == 401


def test_corrections_do_not_rewrite_earlier_beliefs(client: TestClient) -> None:
    root = "/api/v1/scenes"
    path = root + "/" + client.post(root, json={"name": "History"}).json()["id"]
    at = "2026-01-01T00:00:00Z"
    later = "2026-01-01T00:01:00Z"
    tile = {
        "id": "seat",
        "class": "chair",
        "layer": "tiles",
        "pose": [0, 0, 0, 0, 0, 0, 1],
        "bounds": [0, 0, 0, 1, 1, 1],
        "provenance": "inferred",
        "evidenceRefs": ["camera:42"],
    }
    event = {"time": at, "kind": "removed", "elementRefs": ["seat"], "payload": {}}
    batch = path + "/versions/batch"
    removal, original, observed = client.post(
        batch,
        json=[
            {"op": "remove", "id": "seat", "effectiveAt": at},
            {"op": "event", "event": event},
            {"op": "upsert", "effectiveAt": later, "element": {**tile, "provenance": "observed"}},
        ],
    ).json()
    assert removal["createdAt"] == observed["createdAt"]
    correction = {
        "op": "event",
        "event": {**event, "kind": "occluded", "revises": original["eventId"]},
    }
    assert (
        client.post(
            batch, json=[correction, {"op": "upsert", "effectiveAt": at, "element": tile}]
        ).status_code
        == 200
    )
    old = client.get(
        path + "/snapshot", params={"at": at, "as_believed_at": observed["createdAt"]}
    ).json()
    assert old["scene"]["version"] == 3
    assert old["events"][0]["kind"] == "removed"
    assert old["elements"] == []
    new = client.get(path + "/snapshot", params={"at": at}).json()
    assert [e["kind"] for e in new["events"]] == ["occluded"]
    assert new["elements"][0]["supersededAt"] == later
    assert (
        client.get(path + "/elements", params={"at": later}).json()[0]["provenance"] == "observed"
    )
    assert client.post(batch, json=[{"op": "remove", "id": "seat"}, correction]).status_code == 409
    assert client.get(path).json()["version"] == 5


def test_every_scene_read_requires_operator(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    root = "/api/v1/scenes"
    scene_id = client.post(root, json={"name": "Private"}).json()["id"]
    path = root + "/" + scene_id
    sid = client.post(path + "/sensors", json={"kind": "camera", "name": "East"}).json()["id"]
    token = secrets.token_hex()
    monkeypatch.setattr(get_settings(), "api_write_token", token)
    resources = {
        root: 200,
        "/v1/scenes": 200,
        path: 200,
        path + "/sensors": 200,
        path + "/sensors/" + sid: 200,
        path + "/sensors/" + sid + "/calibration": 200,
        path + "/elements": 200,
        path + "/events": 200,
        path + "/versions": 200,
        path + "/snapshot": 200,
        path + "/previews/1": 404,
        path + "/library": 200,
        path + "/library/classes/1/chair": 404,
        path + "/library/instances/1/" + str(uuid4()): 404,
    }
    for url, status in resources.items():
        assert client.get(url).status_code == 401
        assert client.get(url, headers={"Authorization": "Bearer invalid"}).status_code == 401
        assert client.get(url, headers={"Authorization": "Bearer " + token}).status_code == status


def test_composite_reads_allow_concurrent_writers(client: TestClient, engine: Any) -> None:
    from sqlalchemy import event, text

    root = "/api/v1/scenes"
    scene_id = client.post(root, json={"name": "Room"}).json()["id"]
    isolation = []

    def check(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        if "FROM scenes" not in statement or "scenes.name" not in statement:
            return
        # Take the writer lock during the read, in an independent transaction.
        with engine.begin() as writer:
            writer.execute(
                text("SELECT id FROM scenes WHERE id=:id FOR UPDATE NOWAIT"), {"id": scene_id}
            )
        isolation.append(conn.scalar(text("SHOW transaction_isolation")))

    event.listen(engine, "after_cursor_execute", check)
    try:
        for suffix in ("/snapshot", "/library"):
            assert client.get(f"{root}/{scene_id}{suffix}").status_code == 200
    finally:
        event.remove(engine, "after_cursor_execute", check)
    assert isolation == ["repeatable read", "repeatable read"]


def test_presence_and_deletion(client: TestClient, monkeypatch: MonkeyPatch, db: Session) -> None:
    root = "/api/v1/scenes"
    scan = str(uuid4())
    scene = client.post(root, json={"name": "Simulated", "scanId": scan}).json()["id"]
    other = client.post(root, json={"name": "Other"}).json()["id"]
    path = root + "/" + scene
    sid = client.post(
        path + "/sensors", json={"name": "Simulated", "kind": "phone", "simulated": True}
    ).json()["id"]
    settings = get_settings()
    monkeypatch.setattr(settings, "livekit_url", "ws://localhost")
    monkeypatch.setattr(settings, "livekit_api_key", secrets.token_hex())
    monkeypatch.setattr(settings, "livekit_api_secret", secrets.token_hex())
    members = ["viewer:" + str(uuid4()), "worker:" + str(uuid4())]

    async def rooms(*args: Any) -> Any:
        return api.ListRoomsResponse(
            rooms=[api.Room(name="scene-" + scene), api.Room(name="scene-" + other)]
        )

    async def participants(*args: Any) -> Any:
        return api.ListParticipantsResponse(
            participants=[api.ParticipantInfo(identity=i) for i in members]
        )

    from livekit.api.room_service import RoomService

    monkeypatch.setattr(RoomService, "list_rooms", rooms)
    monkeypatch.setattr(RoomService, "list_participants", participants)
    monkeypatch.setattr("app.api.v1.scenes.ROOMS_S", 0)  # The room changes between reads here.
    active = root + "/active"
    assert client.get(active).json() == []
    members.append("sensor:" + sid)
    assert client.get(active).json() == [scene]
    assert client.post(f"{root}/phone/{scan}/stop").is_success
    assert client.get(active).json() == [scene]  # observing
    pose = [0, 0, 0, 0, 0, 0, 1]
    sensor = path + "/sensors/" + sid
    assert client.put(
        sensor + "/calibration",
        json={"pose": pose, "quality": 1, "method": "fixture", "intrinsics": [1] * 4},
    ).is_success
    tile = {
        "id": "tile",
        "class": "spz",
        "layer": "photo",
        "pose": pose,
        "bounds": [0] * 6,
        "provenance": "observed",
        "evidenceRefs": [sid],
    }
    assert client.post(
        path + "/versions/batch",
        json=[
            {"op": "upsert", "element": tile, "previewBase64": "YQ==", "expectedVersion": 0},
            {
                "op": "event",
                "event": {
                    "kind": "test",
                    "sensorId": sid,
                    "time": "2026-01-01T00:00:00Z",
                    "payload": {},
                    "elementRefs": ["tile"],
                },
            },
        ],
    ).is_success
    db.add(LibraryEntry(scene_id=UUID(scene), kind="classes", key="box", version=1, data={}))
    db.commit()
    assert client.delete(sensor).is_success
    assert client.get(active).json() == []
    token = secrets.token_hex()
    monkeypatch.setattr(settings, "api_write_token", token)
    assert client.delete(path).status_code == client.get(active).status_code == 401
    headers = {"Authorization": "Bearer " + token}
    assert client.delete(path, headers=headers).status_code == 204
    assert client.get(path, headers=headers).status_code == 404
    assert client.get(root + "/" + other, headers=headers).is_success
    # Deletion is soft for seven days. The purge then removes everything it owns.
    from datetime import timedelta

    from app.services import place_retention

    db.expire_all()
    head = db.get(Scene, UUID(scene))
    assert head and head.deleted_at
    # The place took its visits with it at the same moment. Age both: a visit
    # still inside its own window keeps the place (place_retention.purge).
    for visit in db.scalars(select(SceneScan).where(SceneScan.scene_id == head.id)):
        assert visit.deleted_at == head.deleted_at
        visit.deleted_at -= timedelta(days=8)
    head.deleted_at -= timedelta(days=8)
    db.commit()
    place_retention.purge(db, write=True)
    db.commit()
    for table in (Sensor, Element, Revision, SceneEvent, ScenePreview, LibraryEntry):
        assert not db.scalar(select(table).where(table.scene_id == UUID(scene)))
    assert not db.scalar(select(Calibration).where(Calibration.sensor_id == UUID(sid)))


def test_rollout_columns_are_preserved_but_not_exposed_as_the_current_visit(
    client: TestClient, db: Session
) -> None:
    root = "/api/v1/scenes"
    place = client.post(root, json={"name": "Studio"}).json()
    row = db.get(Scene, UUID(place["id"]))
    assert row is not None
    old = uuid4()
    row.legacy_scan_id = old
    row.legacy_quality = "max"
    db.commit()
    current = client.get(root + "/" + place["id"]).json()
    # Migration 0044 mirrors old writers into a visit. A subsequent visit
    # must win even while the legacy columns still point to the first one.
    assert current["scanId"] == str(old) and current["quality"] == "max"
    new = uuid4()
    db.add(SceneScan(id=new, scene_id=row.id))
    db.commit()
    current = client.get(root + "/" + place["id"]).json()
    assert current["scanId"] == str(new) and current["quality"] is None
    db.expire_all()
    assert row.legacy_scan_id == old


def test_manual_fix_wins_over_inflight_solve(client: TestClient) -> None:
    path = "/api/v1/scenes"
    path += "/" + client.post(path, json={"name": "Simulated"}).json()["id"] + "/sensors"
    sid = client.post(path, json={"kind": "browser", "name": "Desk"}).json()["id"]
    path += "/" + sid + "/calibration"
    lost = {
        "intrinsics": [521, 521, 319.5, 179.5],
        "pose": [0, 0, 0, 0, 0, 0, 1],
        "quality": 0,
        "method": "SIFT",
        "registration": "lost",
        "reason": "Too little texture",
    }
    assert client.put(path + "?expectedVersion=0", json=lost).json()["reason"] == lost["reason"]
    manual = dict(
        lost,
        method="manual",
        quality=0.9,
        resolution=[640, 360],
        registration="registered",
        reason=None,
        pose=[1, 2, 3, 0, 0, 0, 1],
    )
    assert client.put(path + "?expectedVersion=1", json=manual).status_code == 200
    assert client.put(path + "?expectedVersion=1", json=lost).status_code == 409
    saved = client.get(path).json()[-1]
    assert saved["method"] == "manual"
    for solve in (
        lost,
        dict(lost, registration="registered", quality=0.1, reason=None),
        dict(lost, method="mesh/SIFT", registration="drift"),
        dict(lost, method="mesh/SIFT", resolution=[480, 640]),
    ):
        assert client.put(path, json=solve).json() == saved
        assert client.put(path + "?expectedVersion=2", json=solve).json() == saved
    assert len(client.get(path).json()) == 2

    moved = dict(lost, method="T2/moving", reason="Camera moved", registration="drift")
    assert client.put(path, json=moved).json() == saved
    drift = client.put(path + "?expectedVersion=2", json=moved).json()
    assert drift == dict(
        saved, registration="drift", reason="Camera moved", version=3, createdAt=drift["createdAt"]
    )
    assert client.put(path, json=lost).json() == drift
    revised = dict(manual, pose=[4, 5, 6, 0, 0, 0, 1])
    restored = client.put(path + "?expectedVersion=3", json=revised).json()
    assert restored["pose"] == revised["pose"] and restored["registration"] == "registered"
    assert client.put(path + "?expectedVersion=2", json=moved).status_code == 409
    assert client.get(path).json()[-1] == restored

    # The owner hands the camera back. Only on purpose, against the exact version.
    retry = dict(lost, method="T2/retry", reason="Search again")
    assert client.put(path, json=retry).json() == restored
    assert client.put(path + "?expectedVersion=3", json=retry).status_code == 409
    assert (
        client.put(path + "?expectedVersion=4", json=dict(retry, registration="registered")).json()
        == restored
    )
    released = client.put(path + "?expectedVersion=4", json=retry).json()
    assert released["version"] == 5 and released["method"] == "T2/retry"
    assert client.get(path).json()[-2] == restored
    found = dict(lost, registration="registered", quality=0.8, reason=None)
    assert client.put(path + "?expectedVersion=5", json=found).json()["version"] == 6


def test_repaired_scan_stop(client: TestClient, db: Session) -> None:
    from datetime import UTC, datetime, timedelta

    for seconds, root in [(-10, "scenes"), (105, "places"), (7200, "scenes"), (None, "places")]:
        scan_id = uuid4()
        client.post(
            "/api/v1/scenes", json={"name": "Room", "scanId": str(scan_id)}
        ).raise_for_status()
        scan = db.get(SceneScan, scan_id)
        assert scan
        start = datetime.now(UTC) - timedelta(hours=1)
        scan.started_at = start
        db.commit()
        path = f"/api/v1/{root}/phone/{scan_id}/stop"
        before = datetime.now(UTC)
        if seconds is None:
            response = client.post(path)
        else:
            stop = start + timedelta(seconds=seconds)
            response = client.post(path, json={"stoppedAt": stop.isoformat()})
        assert response.is_success
        recorded = datetime.fromisoformat(response.json()["stoppedAt"])
        if seconds is None or seconds > 3600:
            assert before <= recorded <= datetime.now(UTC)
        else:
            assert recorded == max(start, start + timedelta(seconds=seconds))
        retry = client.post(path, json={"stoppedAt": (start + timedelta(seconds=1)).isoformat()})
        assert retry.json()["stoppedAt"] == response.json()["stoppedAt"]
