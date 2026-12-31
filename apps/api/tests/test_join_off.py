from datetime import timedelta
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.models.base import utcnow
from app.models.privacy import ExpiredPrincipal
from app.services.identity import principal_id
from app.storage import S3Storage
from tests.test_places import rooms as rooms
from tests.test_query_counts import counting
from tests.test_scan_lockdown import ORIGIN, bearer, token
from tests.test_scan_lockdown import locked as locked
from tests.test_team_exit import state


def test_signed_in_cost(locked: TestClient, engine: Engine, db: Session) -> None:
    subject = uuid4().hex
    h = bearer(token(subject, email="former@example.com"))
    assert locked.post("/api/v1/me/age", headers=h, json={"confirmed": True}).is_success
    scope = int(state(locked).settings.tenant_rls)
    for route, count in [("me", 4), ("scenes", 6), ("sites", 3)]:
        with counting(engine) as statements:
            response = locked.get("/api/v1/" + route, headers=h)
        assert response.is_success and len(statements) == count + scope
    db.add(
        ExpiredPrincipal(
            principal_id=principal_id(ORIGIN, subject), until_at=utcnow() + timedelta(hours=1)
        )
    )
    db.commit()
    assert locked.get("/api/v1/me", headers=h).status_code == 401


def test_rollback_absence(locked: TestClient) -> None:
    for method, name in (("GET", "pending"), ("POST", "cancel")):
        absent = locked.request(method, "/api/v1/privacy/absent")
        result = locked.request(method, "/api/v1/privacy/" + name)
        assert result.status_code == absent.status_code == 404
        assert result.content == absent.content


def test_previous_image_path() -> None:
    """The prepared rollback uses the same database installer as a normal release."""
    import tomllib
    from pathlib import Path

    root = Path("../..")
    config = tomllib.loads((root / "fly.toml").read_text())
    assert config["deploy"]["release_command"] == "alembic upgrade head"
    assert all("alembic" not in startup for startup in config["processes"].values())
    guide = (root / "docs/ACCOUNTS_GO_LIVE.md").read_text()
    assert "`codex/accounts-way-back`" in guide and "`alembic upgrade head`" in guide
    assert "--skip-release-command" not in guide


def test_keep_visitor_video(db: Session, storage: S3Storage) -> None:
    from app.config import Settings
    from app.models import Report, ScanRequest
    from app.models.account import Account, Person
    from app.services.full_delete import finish_accounts
    from tests.test_rights_records import EMAIL, submission

    settings = Settings(_env_file=None, organizations=False, data_export=False)
    owner = Account(principal_id=uuid4().hex, email=EMAIL, deleted_at=utcnow())
    report = Report(email=EMAIL, reason="Example")
    person = Person(principal_id=owner.principal_id, email=EMAIL)
    db.add(person)
    db.flush()
    visitor = submission(db, storage)
    visitor.requested_by = person.id
    db.add_all([owner, report])
    db.commit()
    key = visitor.video_key
    assert key
    assert finish_accounts(db, stores=[storage], settings=settings) == 1
    db.commit()
    assert owner.principal_id is None
    assert db.scalar(select(ScanRequest.id)) == visitor.id
    assert db.scalar(select(Report.id)) == report.id
    assert storage.head_object(key) is not None


def test_capture_reads(client: TestClient, db: Session, engine: Engine) -> None:
    from app.models import Capture, CaptureKind
    from app.services import capture_bundles

    for size in [1, 8]:
        for _ in range(size):
            bundle = uuid4()
            capture = Capture(
                name="Example",
                slug=f"hex-{bundle}",
                kind=CaptureKind.VIDEO,
                metadata_={"bundleFormat": capture_bundles.FORMAT},
            )
            db.add(capture)
        db.commit()
        key = capture.id
        db.expunge_all()
        with counting(engine) as reads:
            answer = client.get("/api/v1/captures")
        assert answer.is_success and len(answer.json()) == (1 if size == 1 else 9)
        assert not any(s.startswith("SELECT captures.recording_expired_at AS") for s in reads)
        if size == 1:
            initial = len(reads)
        else:
            assert len(reads) == initial
        db.expunge_all()
        with counting(engine) as locks:
            assert capture_bundles.locked_capture(db, key).id == key
        assert len(locks) == 3
        db.expunge_all()
        with counting(engine) as resume:
            response = client.put(
                f"/api/v1/captures/bundles/{bundle}", json={"name": "Example", "kind": "video"}
            )
        assert response.is_success
        assert not any(s.startswith("SELECT captures.recording_expired_at AS") for s in resume)


def test_active_scenes_cost(client: TestClient, db: Session, engine: Engine) -> None:
    from app.api.v1.scenes import room_sensors
    from app.models.scene import Scene, SceneScan, Sensor

    present = []
    for i in range(12):
        place = Scene(name="Room")
        db.add(place)
        db.flush()
        sensor = Sensor(name="Phone", scene_id=place.id, simulated=False, kind="phone")
        db.add(sensor)
        db.flush()
        present.append((place.id, sensor.id))
        if i % 2:
            db.add(SceneScan(scene_id=place.id, sensor_id=sensor.id, deleted_at=utcnow()))
    db.commit()
    client.app.dependency_overrides[room_sensors] = lambda: present  # type: ignore[attr-defined]
    with counting(engine) as reads:
        active = client.get("/api/v1/scenes/active")
    assert active.is_success and set(active.json()) == {str(k) for k, _ in present[::2]}
    if not state(client).settings.tenant_rls:
        assert not any("scene_events" in sql for sql in reads)
