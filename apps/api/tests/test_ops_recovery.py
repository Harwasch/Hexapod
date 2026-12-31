from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from alembic.config import Config
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from alembic import command
from app.db import make_engine
from app.models.account import FOUNDER_ACCOUNT_ID, GUEST_ACCOUNT_ID, Account
from app.models.scene import Scene, SceneScan
from app.scripts import archive, tenant_security
from tests.test_db_backup import BUCKET
from tests.test_db_backup import s3 as s3
from tests.test_organization_rules import place


def test_owner(engine: Engine, monkeypatch: pytest.MonkeyPatch, s3: Any) -> None:
    owner = "drill_" + uuid4().hex
    src, dst = owner + "_src", owner + "_dst"
    url = engine.url.set(username=owner, database=src)
    target = url.set(database=dst)
    source = make_engine(url)
    recovered = make_engine(target)
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as admin:
        admin.exec_driver_sql("CREATE ROLE teloverse_tenant NOLOGIN")
        try:
            admin.exec_driver_sql(f"CREATE ROLE {owner} LOGIN NOINHERIT")
            admin.exec_driver_sql(f"GRANT teloverse_tenant TO {owner}")
            for name in [src, dst]:
                admin.exec_driver_sql(f"CREATE DATABASE {name} OWNER {owner}")
                pre = make_engine(engine.url.set(database=name))
                with pre.begin() as c:
                    c.exec_driver_sql("CREATE EXTENSION postgis")
                    c.exec_driver_sql("CREATE EXTENSION pg_trgm")
                pre.dispose()
            monkeypatch.setenv("ALEMBIC_DATABASE_URL", url.render_as_string(hide_password=False))
            config = Config("alembic.ini")
            command.upgrade(config, "head")
            with source.begin() as c:
                tenant_security.install(c)
            with Session(source) as db:
                row = place(db, GUEST_ACCOUNT_ID)
                scene_id = row.id
            manifest = archive.database(
                s3, BUCKET, "archive/owner/", url.render_as_string(hide_password=False)
            )
            archive.restore(s3, BUCKET, manifest, target.render_as_string(hide_password=False))
            with recovered.connect() as c:
                c.execute(text("SELECT teloverse_scope(:id,NULL)"), dict(id=GUEST_ACCOUNT_ID))
                assert c.scalar(text("SELECT id FROM scenes")) == scene_id
                assert c.scalar(
                    text("select has_sequence_privilege('usage_events_id_seq','usage')")
                )
            with recovered.begin() as c:
                tenant_security.uninstall(c)
            monkeypatch.setenv("ALEMBIC_DATABASE_URL", target.render_as_string(hide_password=False))
            command.downgrade(config, "0091_photo_poses")
            command.upgrade(config, "head")
        finally:
            source.dispose()
            recovered.dispose()
            for name in [src, dst]:
                admin.exec_driver_sql(f"DROP DATABASE IF EXISTS {name}")
            admin.exec_driver_sql(f"DROP ROLE IF EXISTS {owner}")
            admin.exec_driver_sql("DROP ROLE teloverse_tenant")


def test_erasures(
    db: Session, engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.scripts import restore_erasures

    monkeypatch.delenv("OPS_RESTORE_ERASURES", raising=False)
    assert restore_erasures.main() == 0
    customer = Account(principal_id=uuid4().hex, email="sample@example.com")
    db.add(customer)
    db.commit()
    owner = customer.id
    home = place(db, owner).id
    victim = place(db, GUEST_ACCOUNT_ID).id
    keep = place(db, GUEST_ACCOUNT_ID).id
    scan = SceneScan(id=uuid4(), scene_id=keep)
    db.add(scan)
    db.commit()
    visit = scan.id
    db.close()
    path = tmp_path / "ledger"
    monkeypatch.setenv("OPS_RESTORE_ERASURES", "true")
    monkeypatch.setenv("RESTORE_DATABASE_URL", engine.url.render_as_string(hide_password=False))
    monkeypatch.setenv("RESTORE_LEDGER", str(path))
    path.write_text(f"place {victim}\nunknown {visit}\n")
    with pytest.raises(ValueError):
        restore_erasures.main()
    assert db.get(Scene, victim)
    db.close()
    path.write_text(f"place {victim}\nscan {visit}\naccount {owner}\n")
    assert restore_erasures.main() == restore_erasures.main() == 0
    assert db.get_one(Account, owner).principal_id is None
    assert db.get(Scene, home) is None
    assert db.get(Scene, keep)
    assert db.get(Scene, victim) is None
    assert db.get(SceneScan, visit) is None


def test_replay_checks(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.scripts import restore_erasures as replay

    for key in (FOUNDER_ACCOUNT_ID, GUEST_ACCOUNT_ID):
        with pytest.raises(ValueError, match="Reserved account"):
            replay.replay(db, f"account {key}")
        assert not db.dirty
    for line in ("", "place invalid"):
        with pytest.raises(ValueError):
            replay.replay(db, line)
    from unittest.mock import Mock

    purge = Mock(return_value={"waiting": 1})
    monkeypatch.setattr("app.services.place_retention.purge", purge)
    with pytest.raises(ValueError, match="Incomplete purge"):
        replay.replay(db, f"scan {uuid4()}")
    purge.return_value = {"objectsRemaining": 1}
    with pytest.raises(ValueError, match="Incomplete purge"):
        replay.replay(db, f"scan {uuid4()}")
    purge.return_value = {}
    room = place(db, GUEST_ACCOUNT_ID)
    with pytest.raises(ValueError, match="Incomplete erasure"):
        replay.replay(db, f"place {room.id}")
    db.rollback()
    row = Account(email="sample@example.com", principal_id=uuid4().hex)
    db.add(row)
    db.commit()
    with pytest.raises(ValueError, match="Account recovery"):
        replay.replay(db, f"account {row.id}")
