from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.models.account import AuditEvent
from app.models.base import utcnow
from app.models.scene import SceneScan
from app.services import audit
from app.services.tenant_scope import bind
from tests.test_ops_rls import protected as protected
from tests.test_organization_rules import place
from tests.test_organizations import V, login, profile
from tests.test_organizations import api as api
from tests.test_team_exit import state


def test_pinned_audit(engine: Engine, api: TestClient, db: Session, protected: None) -> None:
    org = UUID(profile(api, login(api, "one"))["organization"]["id"])
    other = UUID(profile(api, login(api, "two"))["organization"]["id"])
    head = place(db, org)
    sibling = place(db, org)
    db.add(
        AuditEvent(
            account_id=org, actor_kind="system", action="place.deleted", target_id=sibling.id
        )
    )
    db.commit()
    with Session(engine) as scoped:
        bind(scoped, org, head.id)
        scoped.info["audit"] = {"actor_kind": "system"}
        assert not scoped.scalar(select(AuditEvent.id))
        with pytest.raises(DBAPIError):
            audit.record(scoped, other, "place.deleted", head.id)
            scoped.flush()
        scoped.rollback()
        audit.record(scoped, org, "place.deleted", head.id)
        scoped.commit()
        assert not scoped.scalar(select(AuditEvent.id))
        with pytest.raises(DBAPIError):
            scoped.execute(text("delete from audit_events"))
    assert db.scalar(select(AuditEvent.id).where(AuditEvent.target_id == head.id))


def share(api: TestClient, head_id: UUID, h: dict[str, str], who: str) -> None:
    assert api.post(
        f"{V}/places/{head_id}/shares",
        headers=h,
        json={"email": who + "@example.com", "role": "editor"},
    ).is_success


def test_share_audit(api: TestClient, db: Session, protected: None) -> None:
    h = login(api, "owner")
    editor = login(api, "editor")
    for enabled in [False, True]:
        state(api).settings.tenant_rls = enabled
        head = place(db, profile(api, h)["organization"]["id"])
        scan = SceneScan(scene_id=head.id, stopped_at=utcnow())
        db.add(scan)
        db.commit()
        share(api, head.id, h, "editor")
        path = f"{V}/scenes/{head.id}/scans/{scan.id}"
        assert api.delete(path, headers=editor).status_code == 204
        assert api.post(path + "/restore", headers=editor).is_success
        assert set(
            db.scalars(select(AuditEvent.action).where(AuditEvent.target_id == scan.id))
        ) == {"scan.deleted", "scan.restored"}


def test_live_build(
    api: TestClient, db: Session, protected: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import Mock

    from app.config import get_settings
    from app.models import Capture, CaptureFile, Job
    from app.models.enums import UploadStatus
    from app.services import scan_build, worker_wake
    from tests.test_live_build import photos
    from tests.test_scan_mesh import mesh_place

    monkeypatch.setenv("HEX_PHONE_PHOTOS", "1")
    monkeypatch.setattr(get_settings(), "live_mesh_daily", 10)
    monkeypatch.setattr(worker_wake, "schedule", Mock())
    state(api).settings.live_mesh_daily = 10
    h = login(api, "maker")
    editor = login(api, "builder")
    for enabled in [False, True]:
        state(api).settings.tenant_rls = enabled
        org = UUID(profile(api, h)["organization"]["id"])
        head, scan, capture = mesh_place(db)
        head.owner_id = capture.owner_id = org
        capture.slug = f"hex-{scan.id}"
        capture.metadata_ = {"bundleFormat": "hex-capture-v1"}
        capture.files = [
            CaptureFile(
                filename="capture.hexcap",
                content_type="application/x-hex-capture",
                storage_key=f"captures/{capture.id}/capture.hexcap",
                status=UploadStatus.COMPLETE,
            )
        ]
        db.commit()
        photos(db, scan, 0, 30)
        share(api, head.id, h, "builder")
        response = api.post(
            f"{V}/scenes/{head.id}/build", headers=editor, json={"scanId": str(scan.id)}
        )
        assert response.status_code == 200
        live = db.scalar(
            select(Capture).where(Capture.metadata_["liveScan"].astext == str(scan.id))
        )
        assert live and live.owner_id == org
        assert set(
            db.scalars(select(Job.recipe).where(Job.capture_id.in_([capture.id, live.id])))
        ) == {scan_build.MESH_RECIPE, "live-mesh"}
        if enabled:
            sibling = place(db, org)
            with Session(db.get_bind()) as scoped:
                bind(scoped, org, sibling.id)
                assert scoped.get(Capture, live.id) is None


def test_forecast(api: TestClient, db: Session, protected: None) -> None:
    from datetime import timedelta

    from app.models import Capture, Job
    from app.models.enums import RunStatus
    from app.models.job import JobStep
    from app.services.build_estimate import forecast

    now = utcnow()
    org = UUID(profile(api, login(api, "builder"))["organization"]["id"])
    old = UUID(profile(api, login(api, "earlier"))["organization"]["id"])
    head = place(db, org)
    sibling = place(db, org)
    for i, seconds in enumerate([200, 100, 300, 800, 0]):
        at = now - timedelta(hours=4 - i)
        capture = Capture(
            id=uuid4(),
            owner_id=old if seconds else org,
            slug=uuid4().hex,
            name="Sample",
            kind="video",
            metadata_={"sceneId": str(head.id)},
            attribution=[],
        )
        db.add(capture)
        db.flush()
        job = Job(
            id=uuid4(),
            capture_id=capture.id,
            recipe="photo-mesh",
            recipe_version="1",
            status=RunStatus.COMPLETE if seconds else RunStatus.NOT_STARTED,
            created_at=at,
            finished_at=at + timedelta(seconds=seconds) if seconds else None,
            params={"mesh": {"focus": i, "color": i != 3}},
        )
        job.steps = [
            JobStep(
                stage_id="mesh",
                impl="x",
                ordinal=0,
                metrics={"frames": 50 if seconds else 100, "note": "private"},
                started_at=at,
                finished_at=job.finished_at,
            )
        ]
        if seconds:
            job.steps.append(
                JobStep(
                    stage_id="unrelated",
                    impl="x",
                    ordinal=1,
                    metrics={},
                    started_at=at,
                    finished_at=job.finished_at,
                )
            )
        db.add(job)
        if seconds:
            previous = job.id
    db.commit()
    expected = forecast(db, job, job.steps)
    assert expected.seconds("mesh") == 300
    for pin in [None, head.id]:
        with Session(db.get_bind()) as scoped:
            bind(scoped, org, pin)
            observed = forecast(scoped, job, job.steps)
            assert not observed.rough and observed.seconds("mesh") == expected.seconds("mesh")
            rows = scoped.execute(
                text("select * from public.teloverse_forecast(:id)"), {"id": job.id}
            )
            assert list(rows.keys()) == ["stage", "seconds", "rough"]
            assert rows.tuples().all() == [("mesh", 300, False)]
            assert not scoped.scalar(
                text("select * from public.teloverse_forecast(:id)"), {"id": previous}
            )
            assert not scoped.get(Job, previous)
    with Session(db.get_bind()) as scoped:
        bind(scoped, org, sibling.id)
        assert not scoped.scalar(
            text("select * from public.teloverse_forecast(:id)"), {"id": job.id}
        )
    job.recipe_version = "2"
    db.commit()
    with Session(db.get_bind()) as scoped:
        bind(scoped, org, head.id)
        cold = forecast(scoped, job, job.steps)
        assert cold.rough and cold.seconds("mesh") == 450


def test_installation(engine: Engine) -> None:
    from app.scripts.tenant_security import install, uninstall

    with engine.connect() as c:
        c.exec_driver_sql("CREATE ROLE teloverse_tenant NOLOGIN")
        install(c)
        signatures = (
            "public.teloverse_forecast(uuid)",
            "public.teloverse_run_key(uuid,boolean)",
            "public.teloverse_camera(uuid,text)",
        )
        for signature in signatures:
            assert c.scalar(
                text("""
            SELECT prosecdef AND EXISTS (SELECT FROM unnest(proconfig) AS cfg
               WHERE replace(cfg,' ','')='search_path=pg_catalog,pg_temp')
               AND NOT EXISTS(SELECT FROM aclexplode(proacl) WHERE grantee=0)
               AND has_function_privilege('teloverse_tenant',oid,'execute')
               FROM pg_proc WHERE oid=to_regprocedure(:signature)"""),
                dict(signature=signature),
            )
        assert (
            c.scalar(
                text(
                    "SELECT count(*) FROM pg_policies WHERE tablename='audit_events' AND cmd IN ('SELECT','INSERT')"
                )
            )
            == 2
        )
        uninstall(c)
        for signature in signatures:
            assert (
                c.scalar(text("SELECT to_regprocedure(:signature)"), dict(signature=signature))
                is None
            )
        assert not c.scalar(text("SELECT count(*) FROM pg_policies WHERE tablename='audit_events'"))


def test_prior_policies(engine: Engine) -> None:
    """Quarantine restores can precede the split activity policies and owner functions."""
    from app.scripts.tenant_security import install, uninstall

    with engine.connect() as c:
        c.exec_driver_sql("CREATE ROLE teloverse_tenant NOLOGIN")
        install(c)
        c.exec_driver_sql("DROP POLICY append_event ON public.audit_events")
        c.exec_driver_sql("DROP POLICY retain_events ON public.audit_events")
        c.exec_driver_sql("DROP FUNCTION public.teloverse_forecast(uuid)")
        c.exec_driver_sql("DROP FUNCTION public.teloverse_camera(uuid,text)")
        c.exec_driver_sql("DROP FUNCTION public.teloverse_run_key(uuid,boolean)")
        uninstall(c)
        install(c)
        assert (
            c.scalar(text("SELECT count(*) FROM pg_policies WHERE tablename='audit_events'")) == 3
        )


@pytest.mark.parametrize("operation", ["install", "uninstall"])
def test_maintenance_order(engine: Engine, request: pytest.FixtureRequest, operation: str) -> None:
    """Do not change the catalog row and then wait for a maintenance lock."""
    from typing import Any

    from sqlalchemy import Connection, event

    from app.scripts.tenant_security import install, uninstall

    if operation == "uninstall":
        request.getfixturevalue("protected")
    with engine.connect() as c:
        if operation == "install":
            c.exec_driver_sql("CREATE ROLE teloverse_tenant NOLOGIN")
        held: list[bool] = []

        @event.listens_for(c, "before_cursor_execute")
        def observe(conn: Connection, cursor: Any, statement: str, *args: Any) -> None:
            if statement.startswith(("GRANT ", "REVOKE ")) and " ON public.accounts " in statement:
                held.append(
                    bool(
                        conn.scalar(
                            text("""
                    SELECT true FROM pg_locks WHERE pid=pg_backend_pid() AND granted
                    AND relation='public.accounts'::regclass AND mode='AccessExclusiveLock'
                """)
                        )
                    )
                )

        (install if operation == "install" else uninstall)(c)
        assert held == [True]


def test_device_availability(engine: Engine, api: TestClient, db: Session, protected: None) -> None:
    from app.api.gate import device_owner
    from app.models.account import Account
    from app.services.errors import ForbiddenError

    owner = UUID(profile(api, login(api, "one"))["organization"]["id"])
    other = UUID(profile(api, login(api, "two"))["organization"]["id"])
    head = place(db, owner)
    db.commit()
    with Session(engine) as reader:
        bind(reader, owner, head.id)
        assert reader.get(Account, owner) is None
        device_owner(reader, owner)
        with pytest.raises(ForbiddenError):
            device_owner(reader, other)
        db.get_one(Account, owner).suspended_at = utcnow()
        db.commit()
        with pytest.raises(ForbiddenError):
            device_owner(reader, owner)
