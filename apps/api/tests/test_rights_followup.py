"""Continuity of personal rights during changes in membership, terms and settings."""

import io
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event
from uuid import UUID, uuid4
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.models.account import AccessLog, Account, AuditEvent, Membership
from app.models.base import utcnow
from app.models.privacy import AccountErasure, DataExport
from app.models.scene import Revision, Scene, ScenePreview, SceneScan, Sensor
from app.services import data_export
from app.storage import S3Storage, get_storage
from tests.test_organizations import V, profile, team
from tests.test_privacy import P, fresh, home
from tests.test_privacy import rights as rights
from tests.test_privacy import settings as settings


@pytest.mark.parametrize("mode", ["terms", "suspended"])
def test_access(
    rights: TestClient, settings: Settings, db: Session, storage: S3Storage, mode: str
) -> None:
    rights.app.dependency_overrides[get_storage] = lambda: storage  # type: ignore[attr-defined]
    h = fresh(rights)
    alt = fresh(rights, "alt")
    org = home(rights, h)
    assert rights.post(
        P, headers=h, json={"type": "provider", "version": "2", "enabled": True}
    ).is_success
    if mode == "terms":
        settings.legal_live = True
        settings.terms_version = settings.privacy_version = "next"
        assert rights.get(V + "/scenes", headers=h).status_code == 403
        assert rights.delete(V + "/me", headers=alt).status_code == 202
    else:
        db.get_one(Account, org).suspended_at = utcnow()
        db.commit()
    assert rights.get(P, headers=h).is_success
    for forbidden in (
        {"type": "recording", "version": "1", "enabled": True},
        {"type": "retention", "days": 30},
    ):
        assert rights.post(P, headers=h, json=forbidden).status_code == 403
    assert rights.post(P, headers=h, json={"type": "provider", "enabled": False}).is_success
    assert rights.post(P, headers=h, json={"type": "export"}).is_success
    assert data_export.work(db, settings, [storage])
    job = db.scalars(select(DataExport)).one()
    assert job.state == "Ready"
    assert rights.get(P + f"/export/{job.parts[0]}", headers=h).is_success
    assert rights.post(P, headers=h, json={"type": "delete"}).is_success


def test_privacy_succession(rights: TestClient, db: Session) -> None:
    h = fresh(rights, "boss")
    org = home(rights, h)
    other = UUID(profile(rights, fresh(rights, "next"))["id"])
    t = UUID(team(rights, h)["X-Organization"])
    u = UUID(team(rights, h)["X-Organization"])
    db.add_all([Membership(account_id=i, person_id=other, role="editor") for i in (t, u)])
    db.commit()
    h["X-Organization"] = str(org)
    preview = rights.get(P, headers=h).json()
    assert preview["deletion"]["items"]
    r = rights.post(P, headers=h, json={"type": "delete"})
    assert r.status_code == 409 and r.json()["code"] == "ownership_required"
    assert {x["organizationId"] for x in r.json()["teams"]} == {str(t), str(u)}
    choices = [
        {"action": "transfer", "organizationId": str(t), "personId": str(other)},
        {"action": "delete", "organizationId": str(u)},
    ]
    assert rights.post(P, headers=h, json={"type": "delete", "teams": choices}).status_code == 204
    db.expire_all()
    assert db.get_one(Membership, (t, other)).role == "owner"
    assert db.get_one(Account, u).deleted_at
    assert db.get(AccountErasure, org)


def test_support_pages(rights: TestClient, db: Session) -> None:
    h = fresh(rights)
    org = home(rights, h)
    away = home(rights, fresh(rights, "away"))
    for account in [org] * 52 + [away]:
        db.add(
            AccessLog(
                owner_id=account, scene_id=uuid4(), credential="staff", method="GET", path="/"
            )
        )
    db.commit()
    first = rights.get(P, headers=h).json()["support"]
    assert len(first["visits"]) == 50 and first["nextVisit"]
    second = rights.get(P, params={"beforeVisit": first["nextVisit"]}, headers=h).json()["support"]
    assert len(second["visits"]) == 2 and not second.get("nextVisit")
    assert [int(v["id"]) for v in first["visits"] + second["visits"]] == list(
        db.scalars(
            select(AccessLog.id).where(AccessLog.owner_id == org).order_by(AccessLog.id.desc())
        )
    )


def test_hidden_events(
    rights: TestClient, db: Session, storage: S3Storage, settings: Settings
) -> None:
    h = fresh(rights)
    person = UUID(profile(rights, h)["id"])
    org = home(rights, h)
    now = utcnow()
    place = Scene(owner_id=org, name="Room")
    gone = Scene(owner_id=org, name="Restorable", deleted_at=now)
    db.add_all([place, gone])
    db.flush()
    sensor = Sensor(scene_id=place.id, name="phone", kind="phone", simulated=False)
    db.add(sensor)
    db.flush()
    scan = SceneScan(scene_id=place.id, sensor_id=sensor.id, deleted_at=now)
    db.add(scan)
    db.flush()
    db.add_all(
        [
            Revision(
                scene_id=place.id,
                version=1,
                op="put",
                element_id="agent:model:chair",
                effective_at=now,
            ),
            ScenePreview(scene_id=place.id, version=1, content=b"chair"),
        ]
    )
    for target, action in [
        (scan.id, "scan.created"),
        (scan.id, "scan.deleted"),
        (gone.id, "place.deleted"),
        (gone.id, "place.restored"),
    ]:
        db.add(
            AuditEvent(
                actor_id=person,
                actor_kind="person",
                target_id=target,
                account_id=org,
                action=action,
                at=now,
            )
        )
    db.commit()
    assert rights.post(P, headers=h, json={"type": "export"}).is_success
    assert data_export.work(db, settings, [storage])
    job = db.scalars(select(DataExport)).one()
    with ZipFile(
        io.BytesIO(storage.get_object(data_export.prefix(job) + str(job.parts[0]) + ".zip"))
    ) as z:
        entries = [
            v
            for v in json.loads(z.read("activity.json"))
            if v["action"].startswith(("scan.", "place."))
        ]
        assert len(entries) == 4 and all(
            "target" not in v and v["at"] == now.date().isoformat() for v in entries
        )
        omitted = json.loads(z.read("manifest.json"))["omitted"]
        assert omitted["sharedModels"] == 1 and omitted["reason"]
        for n in z.namelist():
            data = z.read(n)
            assert (
                str(scan.id).encode() not in data
                and str(gone.id).encode() not in data
                and b"chair" not in data
            )


def test_export_lease(
    rights: TestClient,
    db: Session,
    settings: Settings,
    storage: S3Storage,
    sessions: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    h = fresh(rights)
    assert rights.post(P, headers=h, json={"type": "export"}).is_success
    inside, go = Event(), Event()
    real = storage.upload_file
    from typing import Any

    def pause(*args: Any, **kwargs: Any) -> None:
        inside.set()
        assert go.wait(40)
        real(*args, **kwargs)

    monkeypatch.setattr(storage, "upload_file", pause)

    def build() -> bool:
        with sessions() as worker:
            return data_export.work(worker, settings, [storage])

    with ThreadPoolExecutor(2) as pool:
        future = pool.submit(build)
        try:
            assert inside.wait(20)
            row = db.scalars(select(DataExport)).one()
            assert row.lease_until and row.lease_until > utcnow()
            assert not data_export.work(db, settings, [storage])

            def choices() -> None:
                for body in [
                    {"type": "export"},
                    {"type": "recording", "version": "1", "enabled": True},
                ]:
                    assert rights.post(P, headers=h, json=body).is_success

            pool.submit(choices).result(10)
        finally:
            go.set()
        assert future.result()
    db.refresh(row)
    assert row.state == "Ready" and not row.lease_until


def test_second_stage(rights: TestClient, db: Session, settings: Settings) -> None:
    from app.models.agent_run import AgentRun
    from app.services import consents

    h = fresh(rights)
    org = home(rights, h)
    person = UUID(profile(rights, h)["id"])
    scene = Scene(owner_id=org, name="Room")
    db.add(scene)
    db.commit()
    assert rights.post(
        P, headers=h, json={"type": "provider", "version": "2", "enabled": True}
    ).is_success
    assert "openai" not in rights.get(P, headers=h).json()
    settings.openai_version = "first"
    assert rights.get(P, headers=h).json()["openai"] == {"name": "OpenAI", "enabled": False}
    run = AgentRun(scene_id=scene.id, owner_id=org, route="ours", cap_microusd=100)
    db.add(run)
    db.flush()
    consents.authorize_stage(db, settings, run, person)
    assert not consents.openai_allowed(db, settings, run)
    db.commit()
    assert rights.post(
        P, headers=h, json={"type": "openai", "version": "first", "enabled": True}
    ).is_success
    assert rights.get(P, headers=h).json()["openai"]["enabled"]
    assert not consents.openai_allowed(db, settings, run)
    consents.authorize_stage(db, settings, run, person)
    db.commit()
    assert consents.openai_allowed(db, settings, run)
    from app.models.account import Person
    from app.models.privacy import Consent, RunPermission

    decision = db.get_one(Consent, db.get_one(RunPermission, run.id).consent_id)
    decision.document = "Other"
    db.flush()
    assert not consents.openai_allowed(db, settings, run)
    db.rollback()
    for row in (db.get_one(Person, person), db.get_one(Account, org)):
        row.deleted_at = utcnow()
        db.flush()
        assert not consents.openai_allowed(db, settings, run)
        db.rollback()
    for attr in ("owner_id", "scene_id", "id"):
        original = getattr(run, attr)
        with db.no_autoflush:
            setattr(run, attr, uuid4())
            assert not consents.openai_allowed(db, settings, run)
            setattr(run, attr, original)
        db.rollback()
    settings.openai_version = "second"
    assert not consents.openai_allowed(db, settings, run)
    settings.openai_version = "first"
    member = db.get_one(Membership, (org, person))
    member.role = "viewer"
    db.flush()
    assert not consents.openai_allowed(db, settings, run)
    db.rollback()
    assert rights.post(P, headers=h, json={"type": "openai", "enabled": False}).is_success
    assert not consents.openai_allowed(db, settings, run)
    assert rights.post(
        P, headers=h, json={"type": "openai", "version": "first", "enabled": True}
    ).is_success
    assert not consents.openai_allowed(db, settings, run)
    settings.data_export = False
    assert consents.openai_allowed(db, settings, run)


def test_provider_protocol(
    db: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from starlette.requests import Request
    from starlette.responses import Response

    from app.api.v1 import agent_runs as routes
    from app.models.agent_run import AgentRun
    from app.schemas import agent_run as s
    from app.services import agent_runs
    from app.services.errors import ConflictError

    scene, run = uuid4(), uuid4()
    row = AgentRun(id=run, scene_id=scene, owner_id=uuid4(), route="ours", status="running")
    monkeypatch.setattr(agent_runs, "locked", lambda *a: row)
    monkeypatch.setattr(agent_runs, "claim", lambda *a: s.RunClaimed(place_key="synthetic"))
    monkeypatch.setattr(agent_runs, "heartbeat", lambda *a: None)
    monkeypatch.setattr(agent_runs, "check_enabled", lambda *a: None)
    response = Response()
    with pytest.raises(ConflictError):
        routes.claim_run(
            scene, run, db, settings, Request({"type": "http", "headers": []}), response
        )
    req = Request({"type": "http", "headers": [(b"x-provider-checks", b"1")]})
    routes.claim_run(scene, run, db, settings, req, response)
    assert response.headers["x-provider-checks"] == "1"
    routes.beat(row, s.RunBeat(state="running"), db, settings, response)
    assert response.headers["x-openai-allowed"] == "0"
    with pytest.raises(ConflictError, match="OpenAI"):
        agent_runs.reserve(
            db,
            settings,
            row,
            s.ChargeReserve(
                id=uuid4(),
                provider="openai",
                kind="model",
                units=s.ModelUnits(input_tokens=1, output_tokens=1),
            ),
        )
    settings.data_export = False
    response = Response()
    routes.claim_run(scene, run, db, settings, Request({"type": "http", "headers": []}), response)
    routes.beat(row, s.RunBeat(state="running"), db, settings, response)
    assert (
        "x-provider-checks" not in response.headers and "x-openai-allowed" not in response.headers
    )


def test_loopback_only() -> None:
    import sys

    sys.audit("socket.connect", None, ("127.0.0.1", 1))
    with pytest.raises(OSError, match="loopback"):
        sys.audit("socket.connect", None, ("192.0.2.1", 1))
    with pytest.raises(OSError, match="loopback"):
        sys.audit("socket.getaddrinfo", "example.com", 443)


def test_bind_finishing_stage(
    rights: TestClient,
    settings: Settings,
    db: Session,
    storage: S3Storage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.models.agent_run import AgentCredit, AgentRun
    from app.schemas.agent_run import RunCreate, RunOptions
    from app.services import agent_runs, consents

    h = fresh(rights)
    org = home(rights, h)
    person = UUID(profile(rights, h)["id"])
    settings.openai_version = "first"
    scene = Scene(owner_id=org, name="Room")
    db.add_all([scene, AgentCredit(owner_id=org, source="grant", reference=str(uuid4()))])
    db.commit()
    for name in ("provider", "openai"):
        assert rights.post(
            P,
            headers=h,
            json={"type": name, "version": "2" if name == "provider" else "first", "enabled": True},
        ).is_success
    db.info["audit"] = {"actor_id": person, "actor_kind": "person"}
    consents.bind(db, settings, person, scene.id)
    monkeypatch.setattr(agent_runs, "_spawn", lambda *a: None)
    monkeypatch.setattr(agent_runs, "_options", lambda *a: RunOptions(options=[]))
    from app.models.agent_consent import AgentConsent

    decision = AgentConsent(
        scene_id=scene.id,
        enabled=True,
        actor_kind="customer",
        actor_id=org,
        source="web",
        route="ours",
        text_version=1,
    )
    db.add(decision)
    db.flush()
    monkeypatch.setattr(agent_runs, "_consents", lambda *a: {"ours": decision.seq})
    result = agent_runs.create(db, settings, scene.id, org, RunCreate(route="ours"), storage)
    run = db.get_one(AgentRun, result.run.id)
    assert consents.openai_allowed(db, settings, run)
    db.get_one(Account, org).suspended_at = utcnow()
    db.flush()
    assert not consents.openai_allowed(db, settings, run)
    db.rollback()
    scene.deleted_at = utcnow()
    db.flush()
    assert not consents.openai_allowed(db, settings, run)
    db.rollback()


def test_lease_overrun(
    rights: TestClient,
    db: Session,
    storage: S3Storage,
    settings: Settings,
    sessions: sessionmaker[Session],
) -> None:
    from app.services import full_delete
    from tests.test_rights_deletion import Fake

    h = fresh(rights)
    org = home(rights, h)
    assert rights.post(P, headers=h, json={"type": "export"}).is_success
    job = db.scalars(select(DataExport)).one()
    job.lease_until = utcnow() - timedelta(seconds=2)
    db.commit()
    with sessions() as writer:
        assert data_export.claim_writer(writer, job.id)
        assert not data_export.work(db, settings, [storage])
        assert rights.post(P, headers=h, json={"type": "delete"}).is_success
        assert not full_delete.finish_accounts(
            db, utcnow() + timedelta(days=10), settings=settings, stores=[storage], eraser=Fake()
        )
        assert db.get(AccountErasure, org)
        db.rollback()
    assert (
        full_delete.finish_accounts(
            db, utcnow() + timedelta(days=10), settings=settings, stores=[storage], eraser=Fake()
        )
        == 1
    )


@pytest.mark.parametrize("event", ["place.deleted", "scan.deleted"])
def test_hidden_after_purge(
    event: str, rights: TestClient, db: Session, settings: Settings, storage: S3Storage
) -> None:
    h = fresh(rights)
    person = UUID(profile(rights, h)["id"])
    org = home(rights, h)
    unknown = uuid4()
    db.add(
        AuditEvent(
            actor_id=person,
            actor_kind="person",
            target_id=unknown,
            account_id=org,
            action=event,
            at=utcnow(),
        )
    )
    db.commit()
    assert rights.post(P, headers=h, json={"type": "export"}).is_success
    assert data_export.work(db, settings, [storage])
    job = db.scalars(select(DataExport)).one()
    with ZipFile(
        io.BytesIO(storage.get_object(data_export.prefix(job) + str(job.parts[0]) + ".zip"))
    ) as z:
        assert str(unknown).encode() not in z.read("activity.json")


def test_rollback_no_ticket(rights: TestClient, settings: Settings) -> None:
    from app.main import create_app

    h = fresh(rights)
    settings.data_export = False
    app = create_app(settings)
    app.dependency_overrides.update(rights.app.dependency_overrides)  # type: ignore[attr-defined]
    with TestClient(app, follow_redirects=False) as off:
        for path in (P, P + "/", P + "/cancel", P + "/pending", P + "/records"):
            assert off.get(path, headers=h).status_code == 404
            assert off.post(path, headers=h, json={}).status_code == 404


def test_busy_writer_skipped(
    rights: TestClient,
    db: Session,
    storage: S3Storage,
    settings: Settings,
    sessions: sessionmaker[Session],
) -> None:
    for name in ("busy", "ready"):
        h = fresh(rights, name)
        assert rights.post(P, headers=h, json={"type": "export"}).is_success
    first, second = db.scalars(select(DataExport).order_by(DataExport.created_at))
    expired = first.lease_until = utcnow() - timedelta(seconds=2)
    db.commit()
    with sessions() as writer:
        assert data_export.claim_writer(writer, first.id)
        assert data_export.work(db, settings, [storage])
        db.expire_all()
        assert first.lease_until == expired and second.state == "Ready"


@pytest.mark.parametrize("conflict", ["busy", "replaced"])
def test_writer_rechecks_lease(
    rights: TestClient,
    db: Session,
    storage: S3Storage,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    conflict: str,
) -> None:
    h = fresh(rights)
    assert rights.post(P, headers=h, json={"type": "export"}).is_success
    row = db.scalars(select(DataExport)).one()
    key = data_export.prefix(row) + "work"
    storage.put_object(key, b"partial", "application/zip")
    calls = 0

    def claim(session: Session, job_id: UUID) -> bool:
        nonlocal calls
        calls += 1
        if calls == 1:
            return True
        if conflict == "busy":
            return False
        session.get_one(DataExport, job_id).lease_until = utcnow() + timedelta(hours=1)
        session.flush()
        return True

    monkeypatch.setattr(data_export, "claim_writer", claim)
    assert not data_export.work(db, settings, [storage])
    assert calls == 2 and row.state == "Preparing" and storage.head_object(key) is not None
