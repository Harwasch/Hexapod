"""Draw's release endpoints run as the room service on the founder's current place."""

from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.api import gate
from app.config import get_settings
from app.models import DrawView
from app.models.account import FOUNDER_ACCOUNT_ID, GUEST_ACCOUNT_ID, Account, AuditEvent
from app.models.base import utcnow
from app.models.scene import Scene, Sensor
from app.schemas import draw as schema
from app.services import draw
from app.services.errors import NotFoundError
from app.storage import S3Storage, get_storage
from tests.test_draw import CAL, payload
from tests.test_organizations import Headers, V, login, profile
from tests.test_organizations import api as api
from tests.test_organizations import sent as sent
from tests.test_scan_lockdown import bearer
from tests.test_scan_mesh import mesh_place
from tests.test_team_exit import join, state


def room(api: TestClient) -> Headers:
    settings = state(api).settings
    settings.draw_view = "owner"
    settings.draw_models = ("atlas",)
    settings.draw_daily_cap_cents = 100
    settings.draw_request_cap_cents = 50
    settings.founder_emails = "founder@example.com"
    return bearer(gate.live_service_key(settings.api_write_token))


@pytest.mark.parametrize("operation", ["snapshot", "cleanup"])
def test_live_draw(api: TestClient, db: Session, operation: str) -> None:
    head, _, _ = mesh_place(db)
    worker = room(api)
    founder = login(api, "founder")
    operator = bearer(state(api).settings.api_write_token)
    path = f"{V}/scenes/{head.id}/draw/{operation}"
    assert ("GET", V + "/scenes/{scene_id}/draw/" + operation) not in gate.CUSTOMER_ROUTES
    assert api.get(path, headers=founder).status_code == 403
    assert api.get(path, headers=operator).status_code == 403
    assert api.get(path).status_code == 401
    response = api.get(path, headers=worker)
    assert response.status_code == 200
    assert "no-store" in response.headers["cache-control"]
    head.owner_id = GUEST_ACCOUNT_ID
    db.commit()
    assert api.get(path, headers=worker).status_code == 404
    # The release's founder-only check also applies before activation.
    state(api).settings.organizations = False
    assert api.get(path, headers=worker).status_code == 404
    state(api).settings.organizations = True
    head.owner_id = FOUNDER_ACCOUNT_ID
    head.deleted_at = utcnow()
    db.commit()
    assert api.get(path, headers=worker).status_code == 404


def test_snapshot_switch(api: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "organizations", False)
    head, _, capture = mesh_place(db)
    worker = room(api)
    path = f"{V}/scenes/{head.id}/draw/snapshot"
    assert api.get(path, headers=worker).status_code == 200
    capture.owner_id = GUEST_ACCOUNT_ID
    db.commit()
    assert api.get(path, headers=worker).status_code == 404


@pytest.mark.parametrize("field", ["deleted_at", "suspended_at"])
def test_inactive_draw(api: TestClient, db: Session, field: str) -> None:
    head, _, _ = mesh_place(db)
    worker = room(api)
    owner = db.get_one(Account, head.owner_id)
    setattr(owner, field, utcnow())
    db.commit()
    try:
        if field == "suspended_at":
            assert api.post(f"{V}/scenes/{head.id}/draw/claim", headers=worker).status_code == 404
        for action in ("snapshot", "cleanup"):
            assert api.get(f"{V}/scenes/{head.id}/draw/{action}", headers=worker).status_code == 404
    finally:
        setattr(owner, field, None)
        db.commit()


def recovery(api: TestClient, db: Session, place: UUID, phone: UUID) -> DrawView:
    row = draw.reserve(
        db, state(api).settings, place, schema.DrawRequest.model_validate(payload(automatic=True))
    )
    db.flush()
    row.status = "drawing"
    row.lease = uuid4()
    row.source_sensor_ids = [phone]
    row.request = {**row.request, "atlas_cleanup": {"start": 1, "frames": 2, "running": True}}
    db.commit()
    return row


@pytest.mark.parametrize("action", ["cleanup", "cancel", "retry"])
def test_draw_visibility(api: TestClient, db: Session, action: str) -> None:
    head, scan, _ = mesh_place(db)
    worker = room(api)
    founder = login(api, "founder")
    assert scan.sensor_id
    row = recovery(api, db, head.id, scan.sensor_id)
    other = Scene(name="Another")
    db.add(other)
    db.commit()
    path = f"{V}/scenes/{head.id}/draw"
    assert api.get(f"{V}/scenes/{other.id}/draw/cleanup", headers=worker).json() == []
    assert [item["jobId"] for item in api.get(path + "/cleanup", headers=worker).json()] == [
        str(row.id)
    ]
    scan.deleted_at = utcnow()
    db.commit()
    if action == "cleanup":
        assert api.get(path + "/cleanup", headers=worker).json() == []
    elif action == "cancel":
        assert api.post(f"{path}/jobs/{row.id}/cancel", headers=founder).status_code == 404
    else:
        r = api.post(
            path,
            headers=founder,
            json=payload(automatic=True, idempotencyKey=str(row.idempotency_key)),
        )
        assert r.status_code == 404


@pytest.mark.parametrize("invalid", ["foreign", "deleted", "skipped", "retired"])
def test_draw_sources(api: TestClient, db: Session, invalid: str) -> None:
    head, scan, _ = mesh_place(db)
    _, other, _ = mesh_place(db)
    room(api)
    settings = state(api).settings
    row = draw.reserve(db, settings, head.id, schema.DrawRequest.model_validate(payload()))
    db.flush()
    row.status, row.stage, row.lease = "collecting", "preparing", uuid4()
    assert other.sensor_id and scan.sensor_id
    value = dict(
        stage="drawing",
        lease=row.lease,
        estimateUsd=0.05,
        sourceSensorIds=[other.sensor_id if invalid == "foreign" else scan.sensor_id],
    )
    if invalid == "retired":
        db.get_one(Sensor, scan.sensor_id).retired = True
        db.flush()
    if invalid == "deleted":
        scan.deleted_at = utcnow()
        db.flush()
    if invalid == "skipped":
        value["skipped"] = [{"sensorId": str(other.sensor_id), "reason": "unplaced"}]
    progress = schema.DrawProgress.model_validate(value)
    with pytest.raises(NotFoundError):
        draw.progress(db, settings, row, progress, None)
    assert row.status == "collecting"


def test_camera_retry(api: TestClient, db: Session, sent: list[str]) -> None:
    worker = room(api)
    a = login(api, "owner")
    b = join(api, sent, a, "editor", "editor")
    c = join(api, sent, a, "viewer", "viewer")
    head, scan, capture = mesh_place(db)
    head.owner_id = capture.owner_id = UUID(profile(api, a)["organization"]["id"])
    db.commit()
    path = f"{V}/scenes/{head.id}/sensors/{scan.sensor_id}/calibration"
    assert api.put(path, headers=b, json=CAL).status_code == 200
    retry = dict(CAL, method="T2/retry", registration="lost")
    path += "?expectedVersion=1"
    assert api.put(path, headers=c, json=retry).status_code == 403
    assert api.put(path, headers=worker, json=retry).json()["method"] == "manual"
    assert api.put(path, headers=b, json=retry).json()["method"] == "T2/retry"
    assert db.scalar(
        select(AuditEvent).where(
            AuditEvent.account_id == head.owner_id,
            AuditEvent.action == "camera.released",
            AuditEvent.target_id == scan.sensor_id,
        )
    )
    scan.deleted_at = utcnow()
    db.commit()
    assert api.put(path, headers=b, json=retry).status_code == 404


@pytest.mark.parametrize("field", ["hidden", "skipped"])
def test_draw_evidence(api: TestClient, db: Session, field: str) -> None:
    head, scan, _ = mesh_place(db)
    worker = room(api)
    h = login(api, "founder")
    url = f"{V}/scenes/{head.id}/draw"
    row = draw.reserve(
        db, state(api).settings, head.id, schema.DrawRequest.model_validate(payload())
    )
    if field == "hidden":
        row.request = {**row.request, "hidden_sensor_id": str(scan.sensor_id)}
    else:
        row.skipped = [{"sensor_id": str(scan.sensor_id), "reason": "unplaced"}]
    scan.deleted_at = utcnow()
    db.commit()
    assert api.get(url + "/jobs", headers=h).json() == []
    assert api.post(url + "/claim", headers=worker, json={"warm": True}).json() is None
    assert api.post(f"{url}/jobs/{row.id}/cancel", headers=h).status_code == 404


def test_draw_lifecycle(
    api: TestClient, db: Session, storage: S3Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services import live_wake
    from tests.test_draw import encoded

    monkeypatch.setattr(live_wake.WAKER, "nudge", lambda _: None)
    api.app.dependency_overrides[get_storage] = lambda: storage  # type: ignore[attr-defined]
    head, scan, _ = mesh_place(db)
    worker = room(api)
    founder = login(api, "founder")
    url = f"{V}/scenes/{head.id}/draw"
    value = payload(automatic=True)
    job = api.post(url, headers=founder, json=value)
    assert job.status_code == 202
    key = job.json()["id"]
    assert api.post(url, headers=founder, json=value).json()["id"] == key
    lease = api.post(url + "/claim", headers=worker, json={"warm": True}).json()["lease"]
    job_url = url + "/jobs/" + key

    def report(stage: str, **fields: object) -> None:
        result = api.post(
            job_url + "/progress", headers=worker, json=dict(stage=stage, lease=lease, **fields)
        )
        assert result.status_code == 200

    report("preparing")
    report("drawing", estimateUsd=0.04, sourceSensorIds=[str(scan.sensor_id)], atlasFrames=2)
    report("operation", operationId="op_1", terminal=False)
    complete = dict(lease=lease, picture=encoded(), seconds=1, costUsd=0.04, modelVersion="sample")
    scan.deleted_at = utcnow()
    db.commit()
    assert api.post(job_url + "/finish", headers=worker, json=complete).status_code == 404
    scan.deleted_at = None
    db.commit()
    assert api.post(job_url + "/finish", headers=worker, json=complete).status_code == 200
    report("cleanup", unconfirmedAssets=0, terminal=True)
    recorded = list(
        db.scalars(
            select(AuditEvent.action).where(
                AuditEvent.account_id == head.owner_id, AuditEvent.target_id == UUID(key)
            )
        )
    )
    assert sorted(recorded) == [
        "draw.authorized",
        "draw.claimed",
        "draw.cleanup",
        "draw.finished",
        "draw.operation",
        "draw.requested",
    ]


def test_snapshot_move(api: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.api.v1 import draw as routes

    head, _, capture = mesh_place(db)
    worker = room(api)

    def moved(session: Session, place: UUID) -> None:
        head.owner_id = capture.owner_id = GUEST_ACCOUNT_ID
        db.commit()
        original(session, place)

    original = routes.room_source
    monkeypatch.setattr(routes, "room_source", moved)
    assert api.get(f"{V}/scenes/{head.id}/draw/snapshot", headers=worker).status_code == 404


@pytest.mark.parametrize("reference", ["foreign", "hidden", "skipped"])
def test_draw_purge(api: TestClient, db: Session, reference: str) -> None:
    from app.services import full_delete

    head, scan, _ = mesh_place(db)
    other, _, _ = mesh_place(db)
    room(api)
    assert scan.sensor_id
    row = recovery(api, db, other.id if reference == "foreign" else head.id, scan.sensor_id)
    if reference != "foreign":
        row.source_sensor_ids = []
        if reference == "hidden":
            row.request = {**row.request, "hidden_sensor_id": str(scan.sensor_id)}
        else:
            row.skipped = [{"sensor_id": str(scan.sensor_id), "reason": "stale"}]
    scan.deleted_at = utcnow()
    db.info["audit"] = {"actor_kind": "system"}
    db.flush()
    keys = full_delete.scan_copies(db, scan, [], [])
    db.flush()
    assert (draw.key(row, "picture") in keys) == (reference != "foreign")
    assert (db.get(DrawView, row.id) is None) == (reference != "foreign")


@pytest.mark.parametrize("action", ["cancel", "fail", "score"])
def test_draw_outcome(api: TestClient, db: Session, action: str) -> None:
    head, scan, _ = mesh_place(db)
    worker = room(api)
    operator = bearer(state(api).settings.api_write_token)
    assert scan.sensor_id
    row = recovery(api, db, head.id, scan.sensor_id)
    path = f"{V}/scenes/{head.id}/draw/jobs/{row.id}/"
    if action == "cancel":
        row.status = "queued"
        db.commit()
        result = api.post(path + action, headers=operator)
    elif action == "score":
        row.status = "done"
        db.commit()
        result = api.put(path + action, headers=operator, json={"score": "good"})
    else:
        result = api.post(
            path + action,
            headers=worker,
            json={"errorCode": "timeout", "billed": False, "lease": str(row.lease)},
        )
    assert result.is_success
    event = db.scalar(
        select(AuditEvent).where(
            AuditEvent.account_id == head.owner_id, AuditEvent.target_id == row.id
        )
    )
    assert (
        event
        and event.action
        == {"cancel": "draw.cancelled", "fail": "draw.failed", "score": "draw.scored"}[action]
    )
    assert event.actor_kind == ("key" if action == "fail" else "staff")


def test_snapshot_cost(db: Session, engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    from sqlalchemy import event

    from app.api.v1.draw import scan_snapshot

    head, _, _ = mesh_place(db)
    key = head.id

    def reads(on: bool) -> int:
        monkeypatch.setattr(get_settings(), "organizations", on)
        seen: list[str] = []

        def count(conn: object, cursor: object, stmt: str, *args: object) -> None:
            seen.append(stmt.split()[0].lstrip("("))

        event.listen(engine, "before_cursor_execute", count)
        try:
            with Session(engine) as session:
                assert scan_snapshot(key, session)["scans"]
        finally:
            event.remove(engine, "before_cursor_execute", count)
        assert set(seen) == {"SELECT"}
        return len(seen)

    assert reads(True) <= reads(False) + 1


@pytest.mark.parametrize("action", ["progress", "finish"])
def test_suspension_after_claim(
    api: TestClient, db: Session, storage: S3Storage, action: str
) -> None:
    from tests.test_draw import encoded

    head, scan, _ = mesh_place(db)
    worker = room(api)
    assert scan.sensor_id
    row = recovery(api, db, head.id, scan.sensor_id)
    if action == "progress":
        row.status, row.stage = "collecting", "preparing"
        value = dict(stage="drawing", estimateUsd=0.05, sourceSensorIds=[str(scan.sensor_id)])
    else:
        value = dict(picture=encoded(), seconds=1, costUsd=0.04, modelVersion="sample")
    api.app.dependency_overrides[get_storage] = lambda: storage  # type: ignore[attr-defined]
    owner = db.get_one(Account, head.owner_id)
    owner.suspended_at = utcnow()
    db.commit()
    try:
        path = f"{V}/scenes/{head.id}/draw/jobs/{row.id}/{action}"
        assert (
            api.post(path, headers=worker, json=dict(value, lease=str(row.lease))).status_code
            == 404
        )
    finally:
        owner.suspended_at = None
        db.commit()
