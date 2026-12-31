from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

import app
from app.config import Settings
from app.db import make_engine
from app.models.account import FOUNDER_ACCOUNT_ID, GUEST_ACCOUNT_ID
from app.models.scene import Scene
from tests.test_organization_rules import place
from tests.test_organizations import V, login, profile
from tests.test_organizations import api as api
from tests.test_place_migration import load
from tests.test_query_counts import counting
from tests.test_team_exit import state


def test_scope_upgrade(engine: Engine, db: Session) -> None:
    scene = place(db, FOUNDER_ACCOUNT_ID)
    migration = load(
        str(Path(app.__file__).resolve().parents[1] / "alembic/versions/0082_tenant_scope.py")
    )
    with engine.connect() as c, Operations.context(MigrationContext.configure(c)):
        migration.downgrade()
        migration.upgrade()
        assert (
            c.scalar(text("select owner_id from scenes where id=:id"), dict(id=scene.id))
            == FOUNDER_ACCOUNT_ID
        )
        assert not c.scalar(
            text("select relrowsecurity from pg_class where oid='scenes'::regclass")
        )
        with pytest.raises(DBAPIError):
            c.execute(
                text("select public.teloverse_scope(:tenant,NULL)"), dict(tenant=GUEST_ACCOUNT_ID)
            )


@pytest.fixture
def protected(engine: Engine, db: Session) -> Iterator[None]:
    from app.scripts.tenant_security import install, uninstall

    with engine.begin() as c:
        c.execute(text("CREATE ROLE teloverse_tenant NOLOGIN"))
        install(c)
    try:
        yield
    finally:
        db.rollback()
        with engine.begin() as c:
            uninstall(c)
            c.execute(text("DROP ROLE teloverse_tenant"))


def test_pool(engine: Engine, db: Session, protected: None) -> None:
    from app.services.tenant_scope import bind

    one = place(db, FOUNDER_ACCOUNT_ID)
    sibling = place(db, FOUNDER_ACCOUNT_ID)
    other = place(db, GUEST_ACCOUNT_ID)
    pool = make_engine(engine.url, pool_size=1, max_overflow=0)
    try:
        with Session(pool) as scoped:
            bind(scoped, one.owner_id, one.id)
            pid = scoped.scalar(text("select pg_backend_pid()"))
            assert scoped.scalars(select(Scene.id)).all() == [one.id]
            scoped.commit()
            assert scoped.scalars(select(Scene.id)).all() == [one.id]
            scoped.rollback()
            assert scoped.scalars(select(Scene.id)).all() == [one.id]
            with pytest.raises(DBAPIError):
                scoped.execute(
                    text("update scenes set owner_id=:owner where id=:id"),
                    dict(owner=other.owner_id, id=one.id),
                )
        with Session(pool) as worker:
            assert worker.scalar(text("select pg_backend_pid()")) == pid
            assert not worker.scalar(text("select current_setting('teloverse.tenant',true)"))
            assert not worker.scalar(text("select current_setting('teloverse.place',true)"))
            assert set(worker.scalars(select(Scene.id))) == {one.id, sibling.id, other.id}
            worker.execute(text("SET LOCAL ROLE teloverse_tenant"))
            assert not worker.scalars(select(Scene.id)).all()
        with Session(pool) as scoped:
            bind(scoped, other.owner_id, None)
            assert scoped.scalar(text("select pg_backend_pid()")) == pid
            assert scoped.scalars(select(Scene.id)).all() == [other.id]
            assert scoped.get(Scene, one.id) is None
            assert (
                scoped.scalar(text("delete from scenes where id=:id returning id"), dict(id=one.id))
                is None
            )
            with pytest.raises(DBAPIError):
                scoped.add(Scene(name="Wrong", owner_id=one.owner_id))
                scoped.flush()
    finally:
        pool.dispose()


def test_coverage(engine: Engine, protected: None) -> None:
    with engine.begin() as c:
        c.execute(text("SET LOCAL ROLE teloverse_tenant"))
        enabled = set(
            c.scalars(
                text("""select relname from pg_class where relnamespace='public'::regnamespace
        and row_security_active(oid)""")
            )
        )
        assert enabled == set(
            [
                "accounts",
                "scenes",
                "captures",
                "sites",
                "place_keys",
                "support_grants",
                "access_log",
                "deletion_receipts",
                "usage_events",
                "scan_requests",
                "agent_runs",
                "agent_credits",
                "memberships",
                "organization_invites",
                "place_shares",
                "invite_deliveries",
                "audit_events",
                "people",
                "share_sessions",
                "scene_scans",
                "scene_sensors",
                "scene_alerts",
                "alert_checks",
                "scene_versions",
                "scene_elements",
                "scene_events",
                "scene_previews",
                "place_pairings",
                "tapo_bridges",
                "phone_places",
                "place_links",
                "scene_placements",
                "scene_nudges",
                "agent_steps",
                "agent_consents",
                "agent_charges",
                "draw_views",
                "scene_library",
                "sim_scenes",
                "sensor_calibrations",
                "sensor_presence",
                "placement_attempts",
                "capture_devices",
                "capture_files",
                "scan_entities",
                "jobs",
                "job_steps",
                "artifacts",
                "bundle_segments",
                "ask_runs",
                "site_frames",
                "site_check_targets",
                "assets",
                "epochs",
                "camera_bookmarks",
                "epoch_maps",
            ]
        )
        assert not c.scalar(
            text("select has_table_privilege(current_user,'audit_events','DELETE')")
        )
        assert not c.scalar(text("select has_table_privilege(current_user,'scenes','TRUNCATE')"))


def test_gate_scope(api: TestClient, db: Session, engine: Engine, protected: None) -> None:
    settings = state(api).settings
    assert not Settings(_env_file=None).tenant_rls
    a, b = login(api, "one"), login(api, "two")
    own = place(db, profile(api, a)["organization"]["id"])
    other = place(db, profile(api, b)["organization"]["id"])
    assert api.post(
        V + f"/places/{own.id}/shares",
        headers=a,
        json={"email": "two@example.com", "role": "viewer"},
    ).is_success
    for h, path in [
        (a, "/scenes"),
        (a, f"/scenes/{own.id}"),
        (a, "/memberships"),
        (b, f"/scenes/{own.id}"),
    ]:
        settings.tenant_rls = False
        api.get(V + path, headers=h)
        with counting(engine) as before:
            old = api.get(V + path, headers=h)
        settings.tenant_rls = True
        with counting(engine) as after:
            r = api.get(V + path, headers=h)
        assert old.status_code == r.status_code == 200
        assert old.json() == r.json()
        assert len(after) == len(before) + 1
        assert sum("teloverse_scope" in s for s in after) == 1
    assert (
        api.get(V + "/scenes", headers=a | {"X-Organization": str(other.owner_id)}).status_code
        == 404
    )
    assert api.patch(V + "/people/me", headers=a, json={"name": "Sample"}).is_success
    assert api.get(V + "/activity", headers=a).is_success


def test_role_preconditions(engine: Engine) -> None:
    from app.scripts.tenant_security import install

    with engine.connect() as c:
        c.execute(text("CREATE ROLE teloverse_tenant NOLOGIN BYPASSRLS"))
        with pytest.raises(ValueError):
            install(c)
        c.execute(text("ALTER ROLE teloverse_tenant NOBYPASSRLS"))
        with pytest.raises(DBAPIError):
            c.execute(
                text("SELECT public.teloverse_scope(:tenant,NULL)"), dict(tenant=GUEST_ACCOUNT_ID)
            )
        c.rollback()
        c.execute(text("CREATE ROLE teloverse_tenant NOLOGIN"))
        c.execute(text("ALTER TABLE scenes ENABLE ROW LEVEL SECURITY"))
        with pytest.raises(ValueError):
            install(c)


def test_key_and_founder(api: TestClient, db: Session, engine: Engine, protected: None) -> None:
    from app.services import place_keys
    from tests.test_scan_lockdown import bearer

    settings = state(api).settings
    settings.founder_emails = "founder@example.com"
    f = login(api, "founder")
    g = place(db, GUEST_ACCOUNT_ID)
    _, key = place_keys.issue(
        db, owner_id=g.owner_id, scene_id=g.id, label="sample", scopes=["place:view"]
    )
    db.commit()
    for h, path in [(f, "/scenes"), (bearer(key), f"/scenes/{g.id}")]:
        settings.tenant_rls = False
        with counting(engine) as before:
            assert api.get(V + path, headers=h).is_success
        settings.tenant_rls = True
        with counting(engine) as after:
            assert api.get(V + path, headers=h).is_success
        assert len(after) == len(before) + 1
        assert sum("teloverse_scope" in s for s in after) == 1
    with counting(engine) as operator:
        assert api.get(V + "/scenes", headers=bearer(settings.api_write_token)).is_success
    assert all("teloverse_scope" not in s for s in operator)
