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
        load("alembic/versions/0083_shared_guard.py").downgrade()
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
    assert graph.get_heads() == ["0083_shared_guard"]
    guard = graph.get_revision("0083_shared_guard")
    assert guard and guard.down_revision == "0082_tenant_scope"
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
        assert db.scalar(text("SELECT version_num FROM alembic_version")) == "0083_shared_guard"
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


def test_online_upgrade_can_resume(alembic_config: Config, engine: Engine) -> None:
    """A committed schema step survives an index error and is safe to retry."""
    from sqlalchemy import event
    from sqlalchemy.exc import IntegrityError

    from alembic import command

    observed: list[str] = []
    principal = uuid4().hex * 2
    command.downgrade(alembic_config, "0091_photo_poses")

    def interrupt(conn: object, cursor: object, sql: str, *args: object) -> None:
        observed.append(sql)
        if "CREATE INDEX CONCURRENTLY" in sql and "usage_person" in sql:
            raise RuntimeError("Index interrupted")

    try:
        with engine.begin() as db:
            db.execute(
                text(
                    "INSERT INTO accounts(id,principal_id,created_at) VALUES(gen_random_uuid(),:pid,now())"
                ),
                {"pid": principal},
            )
        event.listen(Engine, "before_cursor_execute", interrupt)
        try:
            with pytest.raises(RuntimeError, match="Index interrupted"):
                command.upgrade(alembic_config, "head")
        finally:
            event.remove(Engine, "before_cursor_execute", interrupt)
        assert any("NOT VALID" in sql and "usage_events" in sql for sql in observed)
        with engine.begin() as db:
            assert db.scalar(text("SELECT version_num FROM alembic_version")) == "0091_photo_poses"
            assert (
                db.scalar(
                    text("SELECT count(*) FROM people WHERE principal_id=:pid"), {"pid": principal}
                )
                == 1
            )
            db.execute(
                text(
                    "INSERT INTO accounts(id,principal_id,created_at) VALUES(gen_random_uuid(),:pid,now())"
                ),
                {"pid": principal[::-1]},
            )
            db.execute(
                text("""INSERT INTO usage_events(owner_id,kind,at)
                         SELECT id,'scan',now() FROM accounts
                         WHERE principal_id IN (:a,:b)"""),
                {"a": principal, "b": principal[::-1]},
            )
        # PostgreSQL leaves an invalid index behind after a failed concurrent build.
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as autocommit:
            with pytest.raises(IntegrityError):
                autocommit.execute(
                    text("CREATE UNIQUE INDEX CONCURRENTLY usage_person ON usage_events ((1))")
                )
            assert autocommit.scalar(
                text(
                    "SELECT NOT indisvalid FROM pg_index WHERE indexrelid='usage_person'::regclass"
                )
            )
    finally:
        command.upgrade(alembic_config, "head")
    with engine.begin() as db:
        assert (
            db.scalar(
                text(
                    "SELECT count(*) FROM people p JOIN memberships m ON m.person_id=p.id "
                    "WHERE principal_id IN (:a,:b) AND role='owner'"
                ),
                {"a": principal, "b": principal[::-1]},
            )
            == 2
        )
        assert db.scalar(
            text("SELECT indisvalid FROM pg_index WHERE indexrelid='usage_person'::regclass")
        )
        db.execute(
            text("""DELETE FROM usage_events WHERE owner_id IN
                    (SELECT id FROM accounts WHERE principal_id IN (:a,:b))"""),
            {"a": principal, "b": principal[::-1]},
        )
        db.execute(
            text("DELETE FROM people WHERE principal_id IN (:a,:b)"),
            {"a": principal, "b": principal[::-1]},
        )
        db.execute(
            text("DELETE FROM accounts WHERE principal_id IN (:a,:b)"),
            {"a": principal, "b": principal[::-1]},
        )


def test_backup_pauses_before_changes(alembic_config: Config, engine: Engine) -> None:
    from alembic.util import CommandError

    from alembic import command

    command.downgrade(alembic_config, "0091_photo_poses")
    try:
        with engine.connect() as reader:
            reader.execute(text("SET LOCAL idle_in_transaction_session_timeout='8s'"))
            reader.execute(text("SELECT id FROM captures LIMIT 1"))
            with pytest.raises(CommandError, match=r"Account upgrade paused.*backup"):
                command.upgrade(alembic_config, "head")
            assert (
                reader.scalar(text("SELECT version_num FROM alembic_version")) == "0091_photo_poses"
            )
            assert reader.scalar(text("SELECT to_regclass('public.people')")) is None
            assert not reader.scalar(
                text(
                    "SELECT EXISTS (SELECT FROM information_schema.columns "
                    "WHERE table_name='accounts' AND column_name='kind')"
                )
            )
    finally:
        command.upgrade(alembic_config, "head")


def test_release_ddl(engine: Engine, alembic_config: Config) -> None:
    """Inspect the transactions PostgreSQL receives on the production Alembic path."""
    from pathlib import Path

    from sqlalchemy import event

    from alembic import command
    from app import account_migration

    # Rule checks install the candidate beside the copied app. Keep clean teardown
    # on the original migration tree even when the altered upgrade fails.
    candidate = Config(alembic_config.config_file_name)
    migrations = Path(account_migration.__file__).resolve().parents[1] / "alembic"
    candidate.set_main_option("script_location", str(migrations))
    batches: list[list[str]] = [[]]

    def record(conn: object, cursor: object, sql: str, *args: object) -> None:
        batches[-1].append(" ".join(sql.split()))

    def committed(conn: object) -> None:
        batches.append([])

    command.downgrade(alembic_config, "0091_photo_poses")
    event.listen(Engine, "before_cursor_execute", record)
    event.listen(Engine, "commit", committed)
    try:
        command.upgrade(candidate, "head")
    finally:
        event.remove(Engine, "before_cursor_execute", record)
        event.remove(Engine, "commit", committed)
        command.upgrade(alembic_config, "head")

    statements = [sql for batch in batches for sql in batch]
    locks = [sql for sql in statements if sql.startswith("LOCK TABLE ")]
    assert len(locks) == 8 and all(sql.endswith(" MODE NOWAIT") for sql in locks)
    assert locks[0].startswith(
        "LOCK TABLE scenes, captures, usage_events, place_keys, scan_requests, accounts, "
        "agent_runs, deletion_receipts IN ACCESS EXCLUSIVE"
    )
    locked = [batch for batch in batches if any(q in locks for q in batch)]
    assert len(locked) == 6
    for batch in locked:
        first_lock = next(i for i, q in enumerate(batch) if q in locks)
        assert "SET LOCAL lock_timeout = '50ms'" in batch[:first_lock]
        assert not any(
            "VALIDATE CONSTRAINT" in q or "WITH batch AS" in q or "CONCURRENTLY" in q for q in batch
        )
    assert sum(q.count("NOT VALID") for q in locked[0]) == 6
    validations = [batch for batch in batches if any("VALIDATE CONSTRAINT" in q for q in batch)]
    assert len(validations) == 6
    assert any("LIMIT 256 FOR SHARE" in q for q in statements if q.startswith("WITH batch AS"))
    assert sum("INDEX CONCURRENTLY IF NOT EXISTS" in q for q in statements) == 4


def test_index_reader_retry(
    engine: Engine, alembic_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    from alembic.util import CommandError

    from alembic import command

    command.downgrade(alembic_config, "0091_photo_poses")
    try:
        with engine.connect().execution_options(isolation_level="REPEATABLE READ") as reader:
            # An earlier snapshot on an unrelated table only blocks the concurrent index.
            reader.execute(text("SELECT version_num FROM alembic_version"))
            monkeypatch.setenv("ALEMBIC_LOCK_TIMEOUT", "500ms")
            with pytest.raises(CommandError, match=r"Account upgrade paused.*Retry"):
                command.upgrade(alembic_config, "head")
            with engine.connect() as check:
                assert (
                    check.scalar(text("SELECT version_num FROM alembic_version"))
                    == "0091_photo_poses"
                )
                assert check.scalar(
                    text(
                        "SELECT NOT indisvalid FROM pg_index WHERE indexrelid='usage_person'::regclass"
                    )
                )
    finally:
        command.upgrade(alembic_config, "head")
    with engine.connect() as check:
        assert check.scalar(text("SELECT version_num FROM alembic_version")) == "0083_shared_guard"
        assert not check.scalar(text("SELECT count(*) FROM pg_index WHERE NOT indisvalid"))


def test_guard_reinstallation(engine: Engine) -> None:
    migration = load("alembic/versions/0083_shared_guard.py")
    with engine.connect() as db, Operations.context(MigrationContext.configure(db)):
        digest = uuid4().bytes
        db.execute(text("INSERT INTO spent_signins VALUES(:d,now())"), {"d": digest})
        db.execute(text("DROP TRIGGER guard_organization ON scenes"))
        migration.upgrade()
        migration.upgrade()
        assert db.scalar(text("SELECT 1 FROM spent_signins WHERE digest=:d"), {"d": digest})
        assert (
            db.scalar(text("SELECT count(*) FROM pg_trigger WHERE tgname='guard_organization'"))
            == 4
        )
        migration.downgrade()
        migration.downgrade()
        assert not db.scalar(text("SELECT to_regclass('spent_signins')"))
