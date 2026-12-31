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


def test_installation(engine: Engine) -> None:
    from app.scripts.tenant_security import install, uninstall

    with engine.connect() as c:
        c.exec_driver_sql("CREATE ROLE teloverse_tenant NOLOGIN")
        install(c)
        assert (
            c.scalar(
                text(
                    "SELECT count(*) FROM pg_policies WHERE tablename='audit_events' AND cmd IN ('SELECT','INSERT')"
                )
            )
            == 2
        )
        uninstall(c)
        assert not c.scalar(text("SELECT count(*) FROM pg_policies WHERE tablename='audit_events'"))
