"""Recovery across storage, identity providers, the audit log and mail."""

from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.models import Capture, CaptureKind, ScanRequest, Site
from app.models.account import AccessLog, Account, AuditEvent, DeletionReceipt, Membership, Person
from app.models.base import utcnow
from app.models.privacy import AccountErasure, Notice
from app.models.scene import Scene
from app.services import account_deletion, full_delete, place_retention, sign_in_erasure
from app.storage import S3Storage
from tests.test_organizations import V, profile, team
from tests.test_privacy import P, fresh, home
from tests.test_privacy import rights as rights
from tests.test_privacy import settings as settings
from tests.test_rights_deletion import Fake


def test_independent_erasure(
    rights: TestClient,
    db: Session,
    settings: Settings,
    storage: S3Storage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    waiting, done = fresh(rights, "waiting"), fresh(rights, "done")
    a, b = home(rights, waiting), home(rights, done)
    places = [Scene(name="A", owner_id=a), Scene(name="B", owner_id=b)]
    db.add_all(places)
    db.commit()
    bad, good = [f"places/{p.id}/picture" for p in places]
    for k in bad, good:
        storage.put_object(k, b"picture", "image/png")
    for h in waiting, done:
        assert rights.post(P, headers=h, json={"type": "delete"}).is_success
    end = utcnow() + timedelta(days=9)
    real = storage.delete_object

    def fail(key: str) -> None:
        if key == bad:
            raise RuntimeError("offline")
        real(key)

    with monkeypatch.context() as patch:
        patch.setattr(storage, "delete_object", fail)
        counts = place_retention.purge(
            db, end, write=True, stores=[storage], settings=settings, eraser=Fake()
        )
        db.commit()
        db.expire_all()
    assert counts["failedPlaces"] == 1 and counts["accounts"] == 1
    assert db.get(Account, a) and not db.get(Account, b)
    assert storage.head_object(bad) and not storage.head_object(good)
    assert (
        place_retention.purge(
            db, end, write=True, stores=[storage], settings=settings, eraser=Fake()
        )["accounts"]
        == 1
    )


def test_account_retry(
    rights: TestClient, db: Session, settings: Settings, storage: S3Storage
) -> None:
    a, b = fresh(rights, "slow"), fresh(rights, "other")
    org, other = home(rights, a), home(rights, b)
    for h in (a, b):
        assert rights.post(P, headers=h, json={"type": "delete"}).is_success
    ticket = db.get_one(AccountErasure, org)
    failing = ticket.subject

    class Delay:
        def erase(self, db: Session, subject: str) -> int:
            if subject == failing:
                raise RuntimeError("offline")
            return 2

    end = utcnow() + timedelta(days=9)
    key = f"people/{ticket.person_id}/picture"
    storage.put_object(key, b"photo", "image/png")
    result = place_retention.purge(
        db, end, write=True, stores=[storage], settings=settings, eraser=Delay()
    )
    db.commit()
    db.expire_all()
    assert result["failedAccounts"] == 1 and not db.get(Account, other)
    assert db.get(AccountErasure, org)
    assert (
        place_retention.purge(
            db, end, write=True, stores=[storage], settings=settings, eraser=Fake()
        )["accounts"]
        == 1
    )
    r = db.scalars(select(DeletionReceipt).where(DeletionReceipt.owner_id == org)).one()
    assert r.counts["objectsAtLeast"] and r.counts["objectsRemaining"] == 0
    assert not storage.head_object(key)


@pytest.mark.parametrize("ending", ["admin", "last"])
def test_team_files(
    rights: TestClient, db: Session, settings: Settings, storage: S3Storage, ending: str
) -> None:
    h = fresh(rights)
    h["X-Organization"] = str(home(rights, h))
    t = team(rights, h)
    org = UUID(t["X-Organization"])
    up = Capture(owner_id=org, slug=uuid4().hex, name="Clip", kind=CaptureKind.VIDEO)
    site = Site(
        owner_id=org,
        slug=uuid4().hex,
        name="House",
        boundary="SRID=4326;MULTIPOLYGON(((0 0,0 1,1 1,1 0,0 0)))",
        centroid="SRID=4326;POINT(0.5 0.5)",
    )
    db.add(AccessLog(owner_id=org, scene_id=uuid4(), credential="staff", method="GET", path="/"))
    db.add_all([up, site])
    db.commit()
    uid, sid = up.id, site.id
    for k in [f"captures/{uid}/source/v", f"sites/{sid}/image"]:
        storage.put_object(k, b"image", "image/png")
    if ending == "admin":
        assert rights.delete(V + "/organization", headers=t).is_success
    else:
        assert rights.delete(V + "/me", headers=h).is_success
    place_retention.purge(
        db,
        utcnow() + timedelta(days=9),
        write=True,
        stores=[storage],
        settings=settings,
        eraser=Fake(),
    )
    db.commit()
    db.expire_all()
    assert not db.get(Capture, uid) and not db.get(Site, sid)
    assert not db.scalar(select(AccessLog).where(AccessLog.owner_id == org))
    from tests.test_data_inventory import assert_erased

    assert_erased(db, [storage], [org, uid, sid])
    assert not storage.list_objects("").objects
    row = db.scalars(select(DeletionReceipt).where(DeletionReceipt.owner_id == org)).one()
    assert row.counts["uploads"] == row.counts["sites"] == 1


def test_team_request(
    rights: TestClient, db: Session, settings: Settings, storage: S3Storage
) -> None:
    a, b = fresh(rights, "boss"), fresh(rights, "helper")
    org = UUID(team(rights, a)["X-Organization"])
    person = UUID(profile(rights, b)["id"])
    db.add(Membership(account_id=org, person_id=person, role="editor"))
    row = ScanRequest(owner_id=org, requested_by=person, email="helper@example.com", name="Helper")
    db.add(row)
    db.flush()
    key = row.video_key = f"scan-requests/{row.id}/video.mp4"
    storage.put_object(key, b"video", "video/mp4")
    rid = row.id
    db.commit()
    assert rights.post(P, headers=b, json={"type": "delete"}).is_success
    place_retention.purge(
        db,
        utcnow() + timedelta(days=9),
        write=True,
        stores=[storage],
        settings=settings,
        eraser=Fake(),
    )
    db.commit()
    db.expire_all()
    kept = db.get_one(ScanRequest, rid)
    assert kept.owner_id == org and kept.requested_by is None and not kept.email and not kept.name
    assert storage.head_object(key)


def test_retry_mail(
    rights: TestClient,
    db: Session,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    now = utcnow()
    monkeypatch.setattr(account_deletion, "utcnow", lambda: now)
    first = Notice(email="bounce@example.com", event="requested")
    db.add_all([first, Notice(email="ok@example.com", event="done")])
    db.commit()
    calls = []

    def send(address: str, body: str) -> None:
        calls.append(address)
        if address.startswith("bounce"):
            from app.services.invite_mail import AddressRefusedError

            raise AddressRefusedError("refused")

    for attempt in range(8):
        assert account_deletion.deliver(db, settings, send)
        if attempt == 0:
            assert account_deletion.deliver(db, settings, send)
            assert calls == ["bounce@example.com", "ok@example.com"]
        assert not account_deletion.deliver(db, settings, send)
        now += timedelta(days=1)
    assert not db.scalar(select(Notice))
    assert "notice" in caplog.text.lower() and "bounce@example.com" not in caplog.text


def test_redaction(rights: TestClient, db: Session, settings: Settings, storage: S3Storage) -> None:
    h = fresh(rights)
    org = home(rights, h)
    person = UUID(profile(rights, h)["id"])
    row = AuditEvent(
        account_id=org,
        actor_id=person,
        actor_kind="person",
        action="person.updated",
        ip="127.0.0.1",
        user_agent="Safari",
    )
    db.add(row)
    db.commit()
    key = row.id
    assert any(
        "activity" in i.lower() for i in rights.get(P, headers=h).json()["deletion"]["items"]
    )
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
    event = db.get_one(AuditEvent, key)
    assert event.action == "person.updated"
    assert event.ip is None and event.user_agent is None and event.actor_id is None


def test_audit_limits(db: Session, settings: Settings) -> None:
    from app.services import audit

    db.connection().exec_driver_sql(Path("scripts/audit_roles.sql").read_text())
    now = utcnow()
    rows = [
        AuditEvent(
            account_id=uuid4(),
            actor_id=uuid4(),
            actor_kind="person",
            action="person.updated",
            ip="127.0.0.1",
            user_agent="Safari",
            at=now - timedelta(days=d),
        )
        for d in (10, 100, 400)
    ]
    db.add_all(rows)
    db.flush()
    a, b, c = [r.id for r in rows]
    audit.expire(db, settings, now)
    db.expire_all()
    assert db.get_one(AuditEvent, c).ip
    settings.activity_days = 365
    settings.activity_address_days = 90
    settings.data_export = False
    audit.expire(db, settings, now)
    db.expire_all()
    assert db.get_one(AuditEvent, c).ip
    settings.data_export = True
    audit.expire(db, settings, now)
    db.expire_all()
    assert db.get_one(AuditEvent, a).ip
    assert not db.get_one(AuditEvent, b).ip and not db.get_one(AuditEvent, b).user_agent
    assert not db.get(AuditEvent, c)
    db.rollback()


def test_staff_ticket(rights: TestClient, settings: Settings, db: Session) -> None:
    from app.services import identity
    from app.services.errors import ConflictError

    h = fresh(rights)
    org = home(rights, h)
    person = db.get_one(Person, UUID(profile(rights, h)["id"]))
    person.principal_id = db.get_one(Account, org).principal_id = identity.principal_id(
        "https://example.com", "test"
    )
    db.commit()
    with pytest.raises(ConflictError):
        account_deletion.request_involuntary(
            db, settings, person.id, staff=uuid4(), reason="scim", subject="other"
        )
    account_deletion.request_involuntary(
        db, settings, person.id, staff=uuid4(), reason="scim", subject="test"
    )
    db.flush()
    ticket = db.get_one(AccountErasure, org)
    assert (
        ticket.subject == "test"
        and ticket.email == person.email
        and ticket.requested_at == person.deleted_at
    )
    assert db.scalar(select(Notice).where(Notice.event == "requested"))


def test_rollback_pending(
    rights: TestClient, settings: Settings, db: Session, storage: S3Storage
) -> None:
    from app.main import create_app

    a, b = fresh(rights, "cancel"), fresh(rights, "finish")
    org, other = home(rights, a), home(rights, b)
    place = Scene(owner_id=other, name="Ticket")
    db.add(place)
    db.commit()
    key = f"places/{place.id}/multipart"
    storage.create_multipart(key, "image/png")
    for h in a, b:
        assert rights.post(P, headers=h, json={"type": "delete"}).is_success
    settings.data_export = False
    app = create_app(settings)
    app.dependency_overrides.update(rights.app.dependency_overrides)  # type: ignore[attr-defined]
    with TestClient(app) as off:
        assert off.get(P + "/pending", headers=a).json()["deletionAt"]
        assert off.get(V + "/scenes", headers=a).status_code == 401
        assert off.post(P + "/cancel", headers=a, json={}).is_success
        assert off.get(P + "/pending", headers=a).status_code == 404
        assert off.get(P, headers=a).status_code == 404
    assert (
        place_retention.purge(
            db,
            utcnow() + timedelta(days=9),
            write=True,
            stores=[storage],
            settings=settings,
            eraser=Fake(),
        )["accounts"]
        == 1
    )
    db.commit()
    db.expire_all()
    assert db.get(Account, org) and not db.get(Account, other)
    assert not storage._client.list_multipart_uploads(Bucket=storage.bucket).get("Uploads")


@pytest.mark.parametrize("mode", ["missing", "outage", "success"])
def test_managed_erase(
    rights: TestClient, db: Session, settings: Settings, storage: S3Storage, mode: str
) -> None:
    a, b = fresh(rights, "owner"), fresh(rights, "other")
    org, other = home(rights, a), home(rights, b)
    for h in a, b:
        assert rights.post(P, headers=h, json={"type": "delete"}).is_success
    ticket = db.get_one(AccountErasure, org)
    subject = ticket.subject
    db.execute(
        text("""CREATE SCHEMA neon_auth;
    CREATE TABLE neon_auth."user"(id text PRIMARY KEY);
    CREATE TABLE neon_auth.session("userId" text);
    CREATE TABLE neon_auth.account("userId" text,"providerId" text,"refreshToken" text,"accessToken" text);
    CREATE TABLE neon_auth.verification(identifier text);
    INSERT INTO neon_auth.verification VALUES
        ('sign-in-otp-Owner@example.com'),('owner@example.com'),('coowner@example.com')""")
    )
    db.execute(
        text("INSERT INTO neon_auth.account VALUES(:s,'apple',:v,NULL)"),
        {"s": subject, "v": None if mode == "missing" else "synthetic"},
    )
    calls = []

    def revoke(value: str, hint: str) -> None:
        calls.append(hint)
        if mode == "outage":
            raise RuntimeError("unavailable")

    end = utcnow() + timedelta(days=8)

    def run(at: int) -> dict[str, int]:
        return place_retention.purge(
            db,
            end + timedelta(hours=at),
            write=True,
            stores=[storage],
            settings=settings,
            eraser=sign_in_erasure.Neon(revoke),
        )

    result = run(0)
    assert not db.scalar(select(Account.id).where(Account.id == other))
    if mode == "outage":
        assert result["failedAccounts"] == 1
        assert db.scalar(select(AccountErasure))
        first = ticket.next_try
        assert first and first > end
        run(0)
        assert len(calls) == 1
        run(24)
        assert ticket.next_try and ticket.next_try - end - timedelta(days=1) > first - end
        assert len(calls) == 2
        run(168)
    assert len(calls) == {"success": 1, "outage": 2, "missing": 0}[mode]
    r = db.scalars(select(DeletionReceipt).where(DeletionReceipt.owner_id == org)).one()
    assert bool(r.counts.get("appleRevocationUnavailable")) == (mode != "success")
    assert list(db.scalars(text("SELECT identifier FROM neon_auth.verification"))) == [
        "coowner@example.com"
    ]
    assert not db.scalar(text("SELECT count(*) FROM neon_auth.account"))
    db.rollback()


def test_deferred_draw(db: Session, settings: Settings, storage: S3Storage) -> None:
    from app.models.draw import DrawView

    now = utcnow()
    place = Scene(name="Room", deleted_at=now - timedelta(days=10))
    db.add(place)
    db.flush()
    view = DrawView(
        scene_id=place.id,
        camera={},
        request={"model": "atlas", "atlas_cleanup": {"operation_id": "sample"}},
        idempotency_key=uuid4(),
        status="failed",
        stage="failed",
        created_at=now,
        deadline=now,
        reserved_micros=0,
        skipped=[],
        source_sensor_ids=[],
    )
    db.add(view)
    db.commit()
    assert (
        place_retention.purge(db, now, write=True, stores=[storage], settings=settings)["waiting"]
        == 1
    )
    assert db.scalar(select(DrawView))
    view.request = {"model": "atlas"}
    db.flush()
    assert (
        place_retention.purge(db, now, write=True, stores=[storage], settings=settings)["places"]
        == 1
    )


def test_raw_derivatives(
    tmp_path: Path,
    sessions: sessionmaker[Session],
    db: Session,
    settings: Settings,
    storage: S3Storage,
) -> None:
    from app.models import CaptureFile, Job
    from app.models.enums import CaptureStatus, RunStatus, UploadStatus

    now = utcnow()
    old = now - timedelta(days=100)
    org = Account(settings={"rawDays": 30})
    db.add(org)
    db.flush()
    ids = sorted(uuid4() for _ in range(102))
    for i, key in enumerate(ids):
        db.add(
            Capture(
                id=key,
                owner_id=org.id,
                kind=CaptureKind.VIDEO,
                slug=uuid4().hex,
                name="Clip",
                status=CaptureStatus.COMPLETE,
                created_at=old,
            )
        )
        db.flush()
        db.add(
            CaptureFile(
                capture_id=key,
                filename="original",
                storage_key=f"captures/{key}/source/raw",
                status=UploadStatus.ABORTED,
                created_at=old,
            )
        )
        if i >= 100:
            db.add(
                CaptureFile(
                    capture_id=key,
                    filename="retry",
                    storage_key=f"captures/{key}/source/retry" if i == 101 else "other/file",
                    status=UploadStatus.COMPLETE,
                    created_at=old,
                )
            )
    job = Job(
        capture_id=ids[-1], recipe="photo-mesh", recipe_version="1", status=RunStatus.COMPLETE
    )
    from app.models.scene import Revision, ScenePreview, SceneScan, Sensor

    place = Scene(owner_id=org.id, name="Room")
    db.add_all([job, place])
    db.flush()
    sensor = Sensor(scene_id=place.id, name="phone", kind="phone", simulated=False)
    db.add(sensor)
    db.flush()
    db.add(SceneScan(scene_id=place.id, sensor_id=sensor.id, capture_id=ids[-1], stopped_at=old))
    for version, prefix in ((1, "kf"), (2, "real")):
        db.add(
            Revision(
                scene_id=place.id,
                version=version,
                op="put",
                element_id=f"{prefix}:{sensor.id}:1",
                effective_at=old,
            )
        )
        db.add(ScenePreview(scene_id=place.id, version=version, content=b"content"))
    db.commit()
    (tmp_path / str(job.id)).mkdir()
    root = f"runs/{job.id}/"
    for name in ("ingest/frames/1.jpg", "stage/photo/frames/2.png", "model/mesh.glb"):
        storage.put_object(root + name, b"sample", "image/jpeg")
    counts = full_delete.expire_raw(db, settings, [storage], now)
    assert counts["recordings"] == 1 and counts["failedRecordings"] == 1
    assert [v.key for v in storage.list_objects(root).objects] == [root + "model/mesh.glb"]
    db.commit()
    from app.services import captures

    assert captures._capture_fields(db.get_one(Capture, ids[-1]))["metadata"]["recordingExpiredAt"]  # type: ignore[index]

    assert list(
        db.scalars(select(ScenePreview.version).where(ScenePreview.scene_id == place.id))
    ) == [2]
    from app.services import jobs
    from app.services.errors import ConflictError
    from app.worker.disk import DiskGuard

    with pytest.raises(ConflictError, match="expired"):
        jobs.retry_job(db, job.id)
    assert DiskGuard(sessions, tmp_path, min_free_gb=1, evict_after_days=30).forget() == [
        str(job.id)
    ]


def test_provider_settlement(
    rights: TestClient, db: Session, settings: Settings, storage: S3Storage
) -> None:
    from app.api.gate import live_service_key
    from app.models.draw import DrawView
    from app.storage import get_storage
    from tests.test_draw import CAMERA
    from tests.test_scan_lockdown import bearer

    assert settings.api_write_token
    worker = bearer(live_service_key(settings.api_write_token))
    settings.draw_view = "owner"
    rights.app.dependency_overrides[get_storage] = lambda: storage  # type: ignore[attr-defined]
    now = utcnow()
    place = Scene(name="Room", deleted_at=now - timedelta(days=10))
    db.add(place)
    db.flush()
    view = DrawView(
        scene_id=place.id,
        camera=CAMERA,
        request={
            "model": "atlas",
            "hidden_sensor_id": None,
            "atlas_cleanup": {"operation_id": "sample", "frames": 1, "start": 0, "running": False},
        },
        idempotency_key=uuid4(),
        lease=uuid4(),
        status="failed",
        stage="failed",
        created_at=now,
        deadline=now,
        reserved_micros=0,
        skipped=[],
        source_sensor_ids=[],
    )
    db.add(view)
    db.commit()
    root = f"{V}/scenes/{place.id}/draw"
    assert rights.get(root + "/snapshot", headers=worker).status_code == 404
    assert not rights.get(root + "/cleanup", headers=fresh(rights)).is_success
    from app.api.v1.scenes import room_sensors

    rights.app.dependency_overrides[room_sensors] = lambda: []  # type: ignore[attr-defined]
    active = rights.get(V + "/scenes/active", headers=worker)
    assert active.json() == [str(place.id)]
    assert active.headers["X-Live-Draw"] == active.headers["X-Live-Draw-Only"] == str(place.id)
    assert rights.get(root + "/cleanup", headers=worker).json()[0]["operationId"] == "sample"
    path = root + f"/jobs/{view.id}/progress"
    data = {"stage": "cleanup", "lease": str(view.lease), "unconfirmedAssets": 0, "terminal": True}
    assert rights.post(path, json=data | {"lease": str(uuid4())}, headers=worker).status_code == 409
    assert rights.post(path, json=data, headers=worker).is_success
    assert rights.get(root + "/cleanup", headers=worker).json() == []
    assert rights.get(V + "/scenes/active", headers=worker).json() == []
    assert (
        place_retention.purge(db, now, write=True, stores=[storage], settings=settings)["places"]
        == 1
    )


def test_rounds_are_independent(
    db: Session, storage: S3Storage, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services import live_build

    old = utcnow() - timedelta(days=10)
    live = [
        Capture(
            kind=CaptureKind.VIDEO,
            slug=live_build.slug_of(key),
            name="Round",
            metadata_={live_build.SCAN: str(key)},
            updated_at=old,
        )
        for key in (uuid4(), uuid4())
    ]
    db.add_all(live)
    db.commit()
    ids = [item.id for item in live]
    bad, good = [f"captures/{key}/frame" for key in ids]
    for k in bad, good:
        storage.put_object(k, b"sample", "image/jpeg")
    real = storage.delete_object

    def fail(key: str) -> None:
        if key == bad:
            raise RuntimeError("offline")
        real(key)

    assert full_delete.purge_rounds(db, [], settings=settings) == 0
    assert db.get(Capture, ids[0]) and db.get(Capture, ids[1])
    counts: dict[str, int] = {}
    with monkeypatch.context() as patch:
        patch.setattr(storage, "delete_object", fail)
        assert full_delete.purge_rounds(db, [storage], settings=settings, failures=counts) == 1
    assert counts["failedRounds"] == 1
    assert storage.head_object(bad) and not storage.head_object(good)
    assert db.get(Capture, ids[0]) and not db.get(Capture, ids[1])
    assert full_delete.purge_rounds(db, [storage], settings=settings, failures=counts) == 1
    assert not storage.head_object(bad)


def test_filter_before_lock(
    db: Session, settings: Settings, storage: S3Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    from typing import Any

    from app.models import CaptureFile, Job
    from app.models.enums import CaptureStatus, UploadStatus

    now = utcnow()
    old = now - timedelta(days=100)
    org = Account(settings={"rawDays": 30})
    db.add(org)
    db.flush()
    for status in ["busy", "aborted", "pending"]:
        item = Capture(
            owner_id=org.id,
            kind=CaptureKind.VIDEO,
            slug=uuid4().hex,
            name="Camera",
            status=CaptureStatus.COMPLETE,
            created_at=old,
        )
        db.add(item)
        db.flush()
        files = {
            "busy": [UploadStatus.COMPLETE],
            "pending": [UploadStatus.COMPLETE, UploadStatus.IN_PROGRESS],
            "aborted": [UploadStatus.ABORTED],
        }[status]
        for i, value in enumerate(files):
            db.add(
                CaptureFile(
                    capture_id=item.id,
                    filename=str(i),
                    storage_key=f"captures/{item.id}/source/{i}",
                    status=value,
                    created_at=old,
                )
            )
        if status == "busy":
            db.add(Job(capture_id=item.id, recipe="sample", recipe_version="one"))
    db.commit()

    def unexpected(*args: Any, **kwargs: Any) -> bool:
        pytest.fail("Ineligible recording reached the storage worker")

    monkeypatch.setattr(full_delete, "_expire_recording", unexpected)
    assert full_delete.expire_raw(db, settings, [storage], now)["recordings"] == 0


def test_redaction_upgrade(db: Session) -> None:
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    import app
    from tests.test_place_migration import load

    version = Path(app.__file__).resolve().parents[1] / "alembic/versions/0079_data_rights.py"
    migration = load(str(version))
    with Operations.context(MigrationContext.configure(db.connection())):
        migration.downgrade()
        migration.upgrade()
    account = Account()
    person = Person(principal_id=uuid4().hex)
    db.add_all([account, person])
    db.flush()
    db.add(
        AccountErasure(
            account_id=account.id, person_id=person.id, subject="sample", requested_at=utcnow()
        )
    )
    actor = AuditEvent(
        account_id=account.id,
        actor_id=person.id,
        actor_kind="person",
        ip="127.0.0.1",
        user_agent="Safari",
        action="person.updated",
    )
    other = AuditEvent(
        account_id=account.id,
        actor_id=uuid4(),
        actor_kind="person",
        target_id=person.id,
        ip="127.0.0.1",
        user_agent="Safari",
        action="membership.removed",
    )
    db.add_all([actor, other])
    db.flush()
    db.delete(person)
    db.flush()
    db.refresh(actor)
    db.refresh(other)
    assert actor.actor_id is None and actor.ip is None and actor.user_agent is None
    assert other.target_id is None and other.ip and other.user_agent and other.actor_id
    assert actor.action == "person.updated" and other.action == "membership.removed"
    db.rollback()


def test_team_waits_for_storage(rights: TestClient, settings: Settings, db: Session) -> None:
    h = fresh(rights)
    tenant = team(rights, h)
    org = UUID(tenant["X-Organization"])
    room = Scene(owner_id=org, name="Recording")
    db.add(room)
    db.commit()
    key = room.id
    assert rights.delete(V + "/organization", headers=tenant).is_success
    result = place_retention.purge(db, utcnow() + timedelta(days=9), write=True, settings=settings)
    assert not result["places"] and db.get(Scene, key) is not None
