"""Viewer and link reads follow current scan visibility even at an earlier cutoff."""

from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.base import utcnow
from app.models.scene import Revision, Scene, SceneEvent, SceneScan, Sensor, SensorPresence
from tests.test_organizations import V, accept, issue, login, team
from tests.test_organizations import api as api
from tests.test_organizations import sent as sent
from tests.test_scan_lockdown import bearer


@pytest.mark.parametrize("surface", ["viewer", "link", "share"])
def test_shared_history(api: TestClient, db: Session, sent: list[str], surface: str) -> None:
    a = team(api, login(api, "owner"))
    org = UUID(a["X-Organization"])
    source = Scene(owner_id=org, name="Room", version=8)
    destination = Scene(owner_id=org, name="Garden")
    db.add_all([source, destination])
    db.flush()

    def phone(scene: Scene) -> Sensor:
        sensor = Sensor(scene_id=scene.id, kind="phone", name="Phone", simulated=False)
        db.add(sensor)
        db.flush()
        return sensor

    old, local, current = phone(source), phone(source), phone(destination)
    at = utcnow() - timedelta(hours=1)
    moved = SceneScan(scene_id=destination.id, sensor_id=current.id, started_at=at, stopped_at=at)
    deleted = SceneScan(scene_id=source.id, sensor_id=local.id, started_at=at, stopped_at=at)
    db.add_all([moved, deleted, SensorPresence(sensor_id=old.id, started_at=at, ended_at=at)])
    db.flush()
    for v, key in enumerate(
        [
            f"kf:{old.id}:1",
            "kept",
            f"mesh:{local.id}:2",
            f"tile:kf:{old.id}:3",
            f"real:{old.id}:4",
            None,
            None,
            None,
        ],
        1,
    ):
        stamp = at + timedelta(minutes=v)
        event_id = None
        if key is None:
            event_id = uuid4()
            db.add(
                SceneEvent(
                    id=event_id,
                    scene_id=source.id,
                    version=v,
                    time=stamp,
                    kind="departed" if v == 6 else "seen",
                    sensor_id=local.id if v == 7 else None,
                    element_refs=[f"kf:{local.id}:123"] if v == 8 else [],
                    payload={"scan": {"id": str(moved.id), "sensorId": str(old.id)}}
                    if v == 6
                    else {},
                )
            )
        db.add(
            Revision(
                scene_id=source.id,
                version=v,
                created_at=stamp,
                effective_at=stamp,
                op="upsert" if key else "event",
                element_id=key,
                event_id=event_id,
            )
        )
    db.commit()
    place = V + f"/places/{source.id}"
    if surface == "link":
        secret = api.post(
            place + "/links",
            headers=a,
            json={"days": 7},
        ).json()["token"]
        h = bearer(api.post(V + "/shares/open", json={"token": secret}).json()["bearer"])
    else:
        h = login(api, "second")
        if surface == "viewer":
            issue(api, a, "second")
            assert accept(api, h, sent[-1]).is_success
            h["X-Organization"] = str(org)
        else:
            assert api.post(
                place + "/shares", headers=a, json={"email": "second@example.com", "role": "viewer"}
            ).is_success

    path = V + f"/scenes/{source.id}"

    def versions() -> list[int]:
        r = api.get(
            path + "/versions",
            headers=h,
            params={"as_believed_at": (at + timedelta(minutes=10)).isoformat()},
        )
        assert r.is_success
        return [row["version"] for row in r.json()]

    assert versions() == list(range(1, 9))
    moved.deleted_at = deleted.deleted_at = utcnow()
    db.commit()
    assert versions() == [2]
    activity = api.get(path + "/activity", headers=h).json()
    assert activity["sensors"] == []
    assert len(activity["spans"]) == 1
    assert activity["lastChangeAt"] == activity["spans"][0]["start"]
    assert str(local.id) not in api.get(path + "/events", headers=h).text
    moved.deleted_at = None
    db.commit()
    assert versions() == [1, 2, 4, 5, 6]


def test_library_evidence_follows_scan_visibility(api: TestClient, db: Session) -> None:
    from app.models.scene import Element
    from app.models.scene_library import LibraryEntry

    h = team(api, login(api, "owner"))
    source = Scene(owner_id=UUID(h["X-Organization"]), name="Room", version=1)
    db.add(source)
    db.flush()
    phone = Sensor(scene_id=source.id, kind="phone", name="Phone", simulated=False)
    db.add(phone)
    db.flush()
    at = utcnow()
    scan = SceneScan(scene_id=source.id, sensor_id=phone.id, started_at=at, stopped_at=at)
    pose = [0, 0, 0, 0, 0, 0, 1]
    bounds = [0, 0, 0, 1, 1, 1]
    key = str(uuid4())
    frame = f"{phone.id}:15"
    obj = dict(
        id=key,
        version=1,
        class_name="box",
        class_version=1,
        stage="big",
        pose=pose,
        size=[1] * 3,
        bounds=bounds,
        parts=[],
        color=0,
        appearance=[0.1] * 3,
        match="known",
        confidence=1,
        before=0,
        score=1,
        properties={},
        simulated=True,
        evidence=[dict(frame=frame, score=1, jpeg="/9j/AA==")],
    )
    element = dict(
        id="library:" + key,
        class_name="box",
        layer="library/big",
        pose=pose,
        bounds=bounds,
        provenance="inferred",
        evidence_refs=["library/instances/1/" + key, frame],
    )
    db.add_all(
        [
            scan,
            LibraryEntry(scene_id=source.id, kind="instances", key=key, version=1, data=obj),
            Revision(
                scene_id=source.id,
                version=1,
                effective_at=at,
                op="upsert",
                element_id=element["id"],
            ),
            Element(scene_id=source.id, id=element["id"], version=1, created_at=at, data=element),
        ]
    )
    db.commit()
    path = V + f"/scenes/{source.id}"
    library = path + "/library"
    historical = library + "/instances/1/" + key
    assert frame in api.get(library, headers=h).text
    assert frame in api.get(historical, headers=h).text
    scan.deleted_at = utcnow()
    db.commit()
    assert api.get(library, headers=h).json()["instances"] == []
    assert api.get(historical, headers=h).status_code == 404
    assert frame not in api.get(path + "/elements", headers=h).text
    scan.deleted_at = None
    db.commit()
    assert frame in api.get(library, headers=h).text


def test_camera_roster(db: Session) -> None:
    from app.api.v1.tapo import roster

    scene = Scene(name="Room")
    db.add(scene)
    db.flush()
    device = Sensor(scene_id=scene.id, kind="tapo", name="Fixed", bridge_slot=1, simulated=False)
    db.add(device)
    db.flush()
    scan = SceneScan(scene_id=scene.id, sensor_id=device.id, stopped_at=utcnow())
    db.add(scan)
    db.commit()
    assert roster(db, scene.id) == [device]
    scan.deleted_at = utcnow()
    db.commit()
    assert roster(db, scene.id) == []


def test_browser_recording_requires_visible_camera(
    db: Session, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.test_browser_camera import room

    room(monkeypatch)
    scene = Scene(name="Room")
    db.add(scene)
    db.flush()
    device = Sensor(scene_id=scene.id, kind="browser", name="Camera", simulated=False)
    db.add(device)
    db.flush()
    db.add(
        SceneScan(scene_id=scene.id, sensor_id=device.id, stopped_at=utcnow(), deleted_at=utcnow())
    )
    db.commit()
    path = V + f"/places/{scene.id}/browser-camera/{device.id}/recordings"
    assert (
        client.post(path, json={"startedAt": utcnow().isoformat(), "durationS": 1}).status_code
        == 404
    )


@pytest.mark.parametrize("read", ["active", "baseline"])
def test_moved_sensor_visibility(client: TestClient, db: Session, read: str) -> None:
    from sqlalchemy import select

    from app.api.deps import _settings
    from app.api.v1 import scenes
    from app.api.v1.places import baseline
    from tests.test_scene_query_counts import place

    source = UUID(place(client, db, "First", 1))
    old = db.scalars(select(SceneScan).where(SceneScan.scene_id == source)).one()
    sensor = old.sensor_id
    assert sensor
    target = Scene(name="Second")
    db.add(target)
    db.flush()
    old.scene_id, old.sensor_id = target.id, None
    db.add(
        SceneEvent(
            scene_id=source,
            time=utcnow(),
            version=2,
            element_refs=[],
            kind="departed",
            payload={"scan": {"id": str(old.id), "sensorId": str(sensor)}},
        )
    )
    db.commit()

    async def present() -> list[tuple[UUID, UUID]]:
        return [(source, sensor)]

    overrides = client.app.dependency_overrides  # type: ignore[attr-defined]
    base = client.app.state.settings  # type: ignore[attr-defined]
    overrides[scenes.room_sensors] = present
    overrides[_settings] = lambda: base.model_copy(
        update={"organizations": True, "data_export": True}
    )

    def shown() -> bool:
        if read == "active":
            return str(source) in client.get(V + "/scenes/active").json()
        return bool(baseline(db, source, sensor))

    assert shown()
    old.deleted_at = utcnow()
    db.commit()
    assert not shown()


def test_active_query_with_switches_off(client: TestClient, db: Session) -> None:
    """With row policies and rights off, the list keeps the released query."""
    from sqlalchemy import event

    from app.api.deps import _settings
    from app.api.v1 import scenes
    from tests.test_scene_query_counts import place

    source = UUID(place(client, db, "First", 1))
    sensor = db.query(SceneScan.sensor_id).filter(SceneScan.scene_id == source).scalar()

    async def present() -> list[tuple[UUID, UUID]]:
        return [(source, sensor)]

    overrides = client.app.dependency_overrides  # type: ignore[attr-defined]
    base = client.app.state.settings  # type: ignore[attr-defined]
    overrides[scenes.room_sensors] = present
    off = {"organizations": False, "data_export": False, "tenant_rls": False}
    overrides[_settings] = lambda: base.model_copy(update=off)
    statements: list[str] = []

    def record(*args: object) -> None:
        statements.append(" ".join(str(args[2]).split()))

    engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", record)
    try:
        assert client.get(V + "/scenes/active").json() == [str(source)]
    finally:
        event.remove(engine, "before_cursor_execute", record)
    (query,) = [s for s in statements if "ORDER BY min(scene_sensors.registered_at)" in s]
    assert (
        "FROM scene_sensors JOIN scenes ON scenes.id = scene_sensors.scene_id"
        " LEFT OUTER JOIN scene_scans ON scene_scans.sensor_id = scene_sensors.id"
        " WHERE scene_scans.deleted_at IS NULL AND" in query
    )
    assert "scene_events" not in query


def test_model_visibility(api: TestClient, db: Session, sent: list[str]) -> None:
    from app.models.scene_library import LibraryEntry
    from app.schemas import modeling as m

    a = team(api, login(api, "a"))
    p = Scene(name="Room", owner_id=UUID(a["X-Organization"]))
    db.add(p)
    db.commit()
    b = login(api, "b")
    issue(api, a, "b")
    assert accept(api, b, sent[-1]).is_success
    sen = Sensor(scene_id=p.id, name="Camera", kind="phone", simulated=False)
    db.add(sen)
    db.flush()
    scan = SceneScan(scene_id=p.id, sensor_id=sen.id, deleted_at=utcnow(), stopped_at=utcnow())
    db.add(scan)
    ref = f"kf:{sen.id}:123"
    met = {k: 0.5 for k, f in m.Metrics.model_fields.items() if f.is_required()}
    part = dict(pose=[0, 0, 0, 0, 0, 0, 1], size=[1, 1, 1], color=1)
    data = dict(
        parent=0,
        author="opus",
        reviewer=None,
        approved=True,
        evidence=[ref],
        held=[ref + "1"],
        samples=[dict(ref=ref, before=met, repeat=met, score=met)],
        before=met,
        score=met,
        objects=[dict(key="a", stage="big", name="a", bounds=[0, 0, 0, 1, 1, 1], parts=[part])],
        source="",
    )
    db.add(LibraryEntry(scene_id=p.id, kind="agent", key="model", version=1, data=data))
    db.commit()
    path = V + f"/scenes/{p.id}/agent/versions/1"
    r = api.get(path, headers=b)
    assert r.is_success and str(sen.id) not in r.text
    schema = api.app.openapi()["components"]["schemas"]["VisibleModel"]  # type: ignore[attr-defined]
    assert all(not schema["properties"][k].get("minItems") for k in ("evidence", "held"))
    scan.deleted_at = None
    db.commit()
    assert ref in api.get(path, headers=b).text
