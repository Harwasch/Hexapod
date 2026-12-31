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
        c.execute(text("CREATE ROLE teloverse_tenant NOLOGIN"))
        with pytest.raises(DBAPIError, match="Tenant policies required"):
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


def test_coverage(engine: Engine) -> None:
    from app.scripts.tenant_security import install

    # Install and inspect in one rolled-back transaction, including under rule removal.
    with engine.connect() as c:
        c.execute(text("CREATE ROLE teloverse_tenant NOLOGIN"))
        install(c)
        c.execute(text("SET LOCAL ROLE teloverse_tenant"))
        enabled = set(
            c.scalars(
                text("""select relname from pg_class where relnamespace='public'::regnamespace
        and row_security_active(oid)""")
            )
        )
        for table, expr in c.execute(
            text("SELECT tablename,qual FROM pg_policies WHERE policyname='scoped'")
        ):
            assert "current_user" in expr.lower() and "teloverse_tenant" in expr
            assert "teloverse.tenant" in expr or "SELECT" in expr, table
        assert enabled == set(
            [
                "signin_links",
                "signin_sessions",
                "signin_policy",
                "signin_recovery",
                "signin_removed",
                "staff",
                "consents",
                "data_exports",
                "account_erasures",
                "expired_principals",
                "agent_permissions",
                "run_permissions",
                "deletion_notices",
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
                "photo_poses",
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
    # The off matrix sets an explicit false. Check the unconfigured default too.
    assert Settings.model_fields["tenant_rls"].default is False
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


def test_scope_sql(engine: Engine, protected: None) -> None:
    from uuid import uuid4

    migration = load(
        str(Path(app.__file__).resolve().parents[1] / "alembic/versions/0082_tenant_scope.py")
    )
    with engine.connect() as c, Operations.context(MigrationContext.configure(c)):
        migration.downgrade()
        migration.upgrade()
        definition = c.scalar(text("select prosrc from pg_proc where proname='teloverse_scope'"))
        assert definition and definition.count(",true)") == 3
        with pytest.raises(DBAPIError), c.begin_nested():
            c.execute(text("SELECT public.teloverse_scope(NULL,NULL)"))
        key = uuid4()
        c.execute(
            text("SELECT public.teloverse_scope(:tenant,:place)"),
            dict(tenant=GUEST_ACCOUNT_ID, place=key),
        )
        assert c.scalar(text("select current_user")) == "teloverse_tenant"
        for setting, expected in (("tenant", GUEST_ACCOUNT_ID), ("place", key)):
            assert c.scalar(
                text("select current_setting(:key,true)"), dict(key="teloverse." + setting)
            ) == str(expected)
        c.rollback()
        assert c.scalar(text("select current_user=session_user"))
        assert not c.scalar(text("select current_setting('teloverse.tenant',true)"))
        assert not c.scalar(text("select current_setting('teloverse.place',true)"))


def test_role_guard(engine: Engine, db: Session) -> None:
    from app.services.tenant_scope import bind

    db.execute(text("select 1"))
    with pytest.raises(RuntimeError):
        bind(db, FOUNDER_ACCOUNT_ID, None)


def test_handler_context() -> None:
    from unittest.mock import Mock, patch
    from uuid import uuid4

    from app.api.gate import Caller
    from app.services.place_keys import PlaceGrant
    from app.services.tenant_scope import protect

    scene = uuid4()
    request = Mock(method="GET", scope={"route": Mock(path_format="/api/v1/scenes/{scene_id}")})
    db = Mock()
    for caller in (
        Caller("customer", GUEST_ACCOUNT_ID, shared_place=scene),
        Caller(
            "place-key",
            GUEST_ACCOUNT_ID,
            place_key=PlaceGrant(uuid4(), GUEST_ACCOUNT_ID, scene, ()),
        ),
    ):
        request.state.caller = caller
        with patch("app.services.tenant_scope.bind") as bind:
            protect(request, db)
            bind.assert_called_once_with(db, GUEST_ACCOUNT_ID, scene)
    request.scope["route"].path_format = "/api/v1/organizations"
    request.state.caller = Caller("customer", GUEST_ACCOUNT_ID)
    with patch("app.services.tenant_scope.bind") as bind:
        protect(request, db)
        bind.assert_not_called()


def test_first_confirmation_cost(api: TestClient, engine: Engine, protected: None) -> None:
    settings = state(api).settings
    with counting(engine) as before:
        login(api, "early")
    settings.tenant_rls = True
    with counting(engine) as after:
        login(api, "later")
    assert len(after) == len(before) + 1


def test_dedicated_role(engine: Engine) -> None:
    from app.scripts.tenant_security import install

    for privilege in (
        "ALTER ROLE teloverse_tenant LOGIN",
        "ALTER ROLE teloverse_tenant CREATEDB",
        "ALTER ROLE teloverse_tenant CREATEROLE",
        "ALTER ROLE teloverse_tenant REPLICATION",
        "GRANT pg_monitor TO teloverse_tenant",
        "GRANT TRUNCATE ON scenes TO teloverse_tenant",
        "GRANT SELECT ON property_answer_memory TO teloverse_tenant",
    ):
        with engine.connect() as c:
            c.execute(text("CREATE ROLE teloverse_tenant NOLOGIN"))
            c.execute(text(privilege))
            with pytest.raises(ValueError, match="unprivileged"):
                install(c)


def test_tenant_columns_have_policies(engine: Engine) -> None:
    from app.scripts.tenant_security import POLICIES

    # Plans can reference a catalog site but belong to the separate land workspace.
    with engine.connect() as c:
        tables = c.scalars(
            text("""
            SELECT DISTINCT t.relname FROM pg_class t
              JOIN pg_attribute a ON a.attrelid = t.oid
            WHERE t.relnamespace = 'public'::regnamespace AND t.relkind IN ('r','p')
              AND a.attname IN ('owner_id','account_id','organization_id','scene_id',
                               'site_id','capture_id','place_id','job_id','sensor_id',
                               'person_id','bundle_id','epoch_id')
        """)
        )
        assert set(tables) - {"plans"} <= set(POLICIES)


def test_snapshot_session(engine: Engine, db: Session, protected: None) -> None:
    from app.api.v1.scenes import snapshot_reader
    from app.services.tenant_scope import bind

    own = place(db, FOUNDER_ACCOUNT_ID)
    place(db, GUEST_ACCOUNT_ID)
    with Session(engine) as session:
        bind(session, own.owner_id, None)
        with counting(engine) as statements:
            for reader in snapshot_reader(session):
                assert reader.scalars(select(Scene.id)).all() == [own.id]
                assert reader.scalar(text("SHOW transaction_isolation")) == "repeatable read"
                assert reader.scalar(text("SHOW transaction_read_only")) == "on"
                reader.rollback()
                assert reader.scalars(select(Scene.id)).all() == [own.id]
        assert sum("teloverse_scope" in s for s in statements) == 2


def test_edit_cost(api: TestClient, db: Session, engine: Engine, protected: None) -> None:
    a = login(api, "one")
    own = place(db, profile(api, a)["organization"]["id"])
    path = V + f"/scenes/{own.id}"
    state(api).settings.tenant_rls = True
    with counting(engine) as statements:
        changed = api.patch(path, headers=a, json={"keepImproving": True})
    assert changed.is_success and changed.json()["keepImproving"]
    assert sum("teloverse_scope" in s for s in statements) == 1
    assert api.get(path, headers=a).json()["keepImproving"]


def test_camera_parents(engine: Engine, db: Session, protected: None) -> None:
    from app.models.scene import PhotoPose
    from app.services.tenant_scope import bind
    from tests.test_photo_poses import build
    from tests.test_pose_organizations import personal_scan, pose

    _, _, one = personal_scan(db)
    _, _, other = personal_scan(db)
    job = build(db, one.id)
    second = build(db, other.id)
    db.add_all([pose(job.id, one.id), pose(job.id, other.id), pose(second.id, one.id)])
    db.commit()
    with Session(engine) as session:
        bind(session, one.owner_id, None)
        assert session.execute(select(PhotoPose.job_id, PhotoPose.capture_id)).tuples().all() == [
            (job.id, one.id)
        ]
