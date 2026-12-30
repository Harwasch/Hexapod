from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from app.models.account import FOUNDER_ACCOUNT_ID, GUEST_ACCOUNT_ID
from tests.test_place_migration import load


def test_upgrade_keeps_owners_and_backfills_people(engine: Engine) -> None:
    migration = load("alembic/versions/0077_organizations.py")
    with engine.connect() as db, Operations.context(MigrationContext.configure(db)):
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
