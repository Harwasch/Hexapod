import pytest
from sqlalchemy import Engine, text


def test_audit_roles(engine: Engine) -> None:
    from pathlib import Path

    from sqlalchemy.exc import DBAPIError

    setup = Path("scripts/audit_roles.sql").read_text()
    with engine.connect() as db:
        for _ in range(2):
            db.exec_driver_sql(setup)
        db.exec_driver_sql("SET LOCAL SESSION AUTHORIZATION teloverse_app")
        key = db.scalar(
            text(
                "INSERT INTO audit_events(account_id,actor_kind,action) "
                "VALUES(gen_random_uuid(),'system','test') RETURNING id"
            )
        )
        for sql in (
            "UPDATE audit_events SET action='x'",
            "DELETE FROM audit_events",
            "TRUNCATE audit_events",
            "ALTER TABLE audit_events DISABLE TRIGGER audit_append_only",
            "SET ROLE teloverse_retention",
        ):
            with pytest.raises(DBAPIError), db.begin_nested():
                db.exec_driver_sql(sql)
        db.exec_driver_sql("RESET SESSION AUTHORIZATION")
        db.exec_driver_sql("SET LOCAL ROLE teloverse_retention")
        assert (
            db.scalar(text("DELETE FROM audit_events WHERE id=:key RETURNING id"), {"key": key})
            == key
        )
        with pytest.raises(DBAPIError), db.begin_nested():
            db.exec_driver_sql("UPDATE audit_events SET action='x'")
