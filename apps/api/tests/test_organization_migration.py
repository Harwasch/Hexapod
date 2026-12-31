from uuid import uuid4

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from app.models.account import FOUNDER_ACCOUNT_ID, GUEST_ACCOUNT_ID
from tests.test_place_migration import load


def test_upgrade_keeps_owners_and_backfills_people(engine: Engine) -> None:
    migration = load("alembic/versions/0077_organizations.py")
    with engine.connect() as db, Operations.context(MigrationContext.configure(db)):
        load("alembic/versions/0081_staff.py").downgrade()
        rights = load("alembic/versions/0079_data_rights.py")
        rights.downgrade()
        migration.downgrade()
        db.execute(
            text("""UPDATE accounts SET principal_id=repeat('a',64), email='owner@example.com',
                         age_minimum=18,age_confirmed_at=now() WHERE id=:id"""),
            {"id": FOUNDER_ACCOUNT_ID},
        )
        db.execute(
            text("""INSERT INTO accounts(id,principal_id,created_at,deleted_at)
                            VALUES (gen_random_uuid(),repeat('b',64),now(),now())""")
        )
        place = uuid4()
        db.execute(
            text("""INSERT INTO scenes (id,name,created_at,version,phone_owned,keep_improving)
                   VALUES (:place,'Home',now(),0,false,false)"""),
            {"place": place},
        )
        migration.upgrade()
        rights.upgrade()
        assert (
            db.scalar(text("SELECT owner_id FROM scenes WHERE id=:place"), {"place": place})
            == FOUNDER_ACCOUNT_ID
        )
        assert (
            db.scalar(
                text("SELECT count(*) FROM memberships WHERE account_id=:id"),
                {"id": GUEST_ACCOUNT_ID},
            )
            == 0
        )
        assert (
            db.scalar(
                text("""SELECT count(*) FROM accounts a WHERE principal_id IS NOT NULL
               AND NOT EXISTS (SELECT FROM memberships m JOIN people p ON p.id=m.person_id
               WHERE m.account_id=a.id AND m.role='owner' AND p.principal_id=a.principal_id
               AND p.email IS NOT DISTINCT FROM a.email AND p.age_minimum IS NOT DISTINCT FROM a.age_minimum
               AND p.age_confirmed_at IS NOT DISTINCT FROM a.age_confirmed_at
               AND p.deleted_at IS NOT DISTINCT FROM a.deleted_at)""")
            )
            == 0
        )


@pytest.mark.parametrize(
    "sql",
    ["UPDATE audit_events SET action='other'", "DELETE FROM audit_events", "TRUNCATE audit_events"],
)
def test_audit_is_append_only(engine: Engine, sql: str) -> None:
    with engine.connect() as db:
        db.execute(
            text("""INSERT INTO audit_events(account_id,actor_kind,action)
                        VALUES (gen_random_uuid(),'system','test')""")
        )
        with pytest.raises(DBAPIError, match="append-only"):
            db.execute(text(sql))


def test_single_organization_head() -> None:
    from alembic.script import ScriptDirectory

    graph = ScriptDirectory.from_config(Config("alembic.ini"))
    assert graph.get_heads() == ["0082_tenant_scope"]
    scope = graph.get_revision("0082_tenant_scope")
    assert scope and scope.down_revision == "0081_staff"
    staff = graph.get_revision("0081_staff")
    assert staff and staff.down_revision == "0080_billing"
    billing = graph.get_revision("0080_billing")
    assert billing and billing.down_revision == "0079_data_rights"
    rights = graph.get_revision("0079_data_rights")
    assert rights and rights.down_revision == "0078_signin"
    signin = graph.get_revision("0078_signin")
    assert signin and signin.down_revision == "0077_organizations"
    head = graph.get_revision("0077_organizations")
    assert head and head.down_revision == "0091_photo_poses"


def test_upgrade_from_video_release(alembic_config: Config, engine: Engine) -> None:
    from alembic import command

    request_id, account_id = uuid4(), uuid4()
    principal = uuid4().hex * 2
    command.downgrade(alembic_config, "0090_scan_request_videos")
    try:
        with engine.begin() as db:
            assert (
                db.scalar(text("SELECT version_num FROM alembic_version"))
                == "0090_scan_request_videos"
            )
            db.execute(
                text("""INSERT INTO accounts (id, principal_id, email, created_at)
                VALUES (:id, :principal, 'member@example.com', now())"""),
                {"id": account_id, "principal": principal},
            )
            db.execute(
                text("""INSERT INTO scan_requests
                (id, created_at, updated_at, name, email, notes, video_token_hash,
                 video_key, video_bytes, video_received_at)
                VALUES (:id, now(), now(), 'Visitor', 'member@example.com', 'Garden',
                        repeat('a', 64), 'sample/video.mp4', 17, now())"""),
                {"id": request_id},
            )
        command.upgrade(alembic_config, "0077_organizations")
        with engine.begin() as db:
            assert (
                db.scalar(text("SELECT version_num FROM alembic_version")) == "0077_organizations"
            )
    finally:
        command.upgrade(alembic_config, "head")
    with engine.begin() as db:
        assert db.scalar(text("SELECT version_num FROM alembic_version")) == "0082_tenant_scope"
        assert (
            db.scalar(
                text("""SELECT m.role FROM memberships m JOIN people p ON p.id=m.person_id
                WHERE m.account_id=:id AND p.principal_id=:principal"""),
                {"id": account_id, "principal": principal},
            )
            == "owner"
        )
        assert db.execute(
            text("""SELECT email,notes,video_key,video_bytes,
                   video_token_hash,video_received_at IS NOT NULL
                   FROM scan_requests WHERE id=:id"""),
            {"id": request_id},
        ).one() == ("member@example.com", "Garden", "sample/video.mp4", 17, "a" * 64, True)
        db.execute(text("DELETE FROM scan_requests WHERE id=:id"), {"id": request_id})
        db.execute(text("DELETE FROM accounts WHERE id=:id"), {"id": account_id})
        db.execute(
            text("DELETE FROM people WHERE principal_id=:principal"), {"principal": principal}
        )
