"""Rolling-deploy safety for 0043/0044 on PostGIS: old writers after the
backfill, the idempotent repair, and downgrades that refuse to lose data."""

from collections.abc import Iterator
from uuid import uuid4

import pytest
from alembic.config import Config
from sqlalchemy import Connection, Engine, insert, text

from alembic import command
from app.models import Capture, CaptureKind


@pytest.fixture
def conn(engine: Engine) -> Iterator[Connection]:
    with engine.connect() as connection:
        transaction = connection.begin()
        try:
            yield connection
        finally:
            transaction.rollback()


def scan(conn: Connection, scan_id: object) -> dict[str, object] | None:
    row = conn.execute(text("SELECT * FROM scene_scans WHERE id=:id"), {"id": scan_id}).mappings()
    found = row.first()
    return dict(found) if found else None


def test_old_writer_after_backfill_is_mirrored(conn: Connection) -> None:
    keys = {"place": uuid4(), "scan": uuid4(), "capture": uuid4(), "anon": uuid4()}
    conn.execute(
        insert(Capture).values(id=keys["capture"], slug="late", name="Late", kind=CaptureKind.VIDEO)
    )
    # A machine still on 0042 starts a visit after the migration ran.
    conn.execute(
        text(
            "INSERT INTO scenes (id,name,scan_id,created_at,version,phone_owned,keep_improving)"
            " VALUES (:place,'During rollout',:scan,now(),0,true,false)"
        ),
        keys,
    )
    row = scan(conn, keys["scan"])
    assert row is not None and row["scene_id"] == keys["place"] and not row["anonymous"]
    # ...then stops it, links its archive and asks for a build.
    conn.execute(
        text(
            "UPDATE scenes SET stopped_at=now(), capture_id=:capture, quality='high' WHERE id=:place"
        ),
        keys,
    )
    row = scan(conn, keys["scan"])
    assert row is not None and row["stopped_at"] is not None
    assert row["capture_id"] == keys["capture"] and row["quality"] == "high"
    # A changed quality from the old writer wins; ON DELETE SET NULL is not a write.
    conn.execute(text("UPDATE scenes SET quality='max' WHERE id=:place"), keys)
    conn.execute(text("DELETE FROM captures WHERE id=:capture"), keys)
    row = scan(conn, keys["scan"])
    assert row is not None and row["quality"] == "max" and row["stopped_at"] is not None
    # New code writes no legacy column, so it creates nothing.
    conn.execute(
        text(
            "INSERT INTO scenes (id,name,created_at,version,phone_owned,keep_improving)"
            " VALUES (:anon,'New',now(),0,false,false)"
        ),
        keys,
    )
    assert (
        conn.execute(
            text("SELECT count(*) FROM scene_scans WHERE scene_id=:anon"), keys
        ).scalar_one()
        == 0
    )


def test_reconcile_is_idempotent_and_fills_only_gaps(conn: Connection) -> None:
    keys = {"place": uuid4(), "scan": uuid4()}
    conn.execute(text("SET LOCAL session_replication_role = replica"))
    # As if the trigger had failed: a legacy visit with no scan row.
    conn.execute(
        text(
            "INSERT INTO scenes (id,name,scan_id,created_at,version,phone_owned,keep_improving,"
            "stopped_at,quality) VALUES (:place,'Missed',:scan,now(),0,true,false,now(),'fast')"
        ),
        keys,
    )
    conn.execute(text("SET LOCAL session_replication_role = origin"))
    assert scan(conn, keys["scan"]) is None
    assert conn.execute(text("SELECT hex_reconcile_legacy_scans()")).scalar_one() == 1
    first = scan(conn, keys["scan"])
    assert first is not None and first["quality"] == "fast" and first["stopped_at"] is not None
    # New code later changed the visit. A re-run never overwrites it.
    conn.execute(text("UPDATE scene_scans SET quality='max' WHERE id=:scan"), keys)
    assert conn.execute(text("SELECT hex_reconcile_legacy_scans()")).scalar_one() == 0
    again = scan(conn, keys["scan"])
    assert again is not None and again["quality"] == "max"
    assert (
        conn.execute(
            text("SELECT count(*) FROM scene_scans WHERE scene_id=:place"), keys
        ).scalar_one()
        == 1
    )


def test_downgrades_refuse_to_lose_data_then_round_trip(
    alembic_config: Config, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("HEX_ALLOW_LOSSY_DOWNGRADE", raising=False)
    place, other = uuid4(), uuid4()
    with engine.begin() as db:
        db.execute(
            text(
                "INSERT INTO scenes (id,name,created_at,version,phone_owned,keep_improving,"
                "deleted_at) VALUES (:p,'Trash',now(),0,true,false,now()),"
                "(:o,'Shared',now(),0,true,false,NULL)"
            ),
            {"p": place, "o": other},
        )
        db.execute(
            text(
                "INSERT INTO scene_scans (id,scene_id,started_at) VALUES"
                " (gen_random_uuid(),:o,now()),(gen_random_uuid(),:o,now())"
            ),
            {"o": other},
        )
    try:
        with pytest.raises(RuntimeError, match="soft-deleted"):
            command.downgrade(alembic_config, "0043_places")
        with engine.connect() as db:
            # Refused before any DDL: the columns and the trash are still there.
            assert db.execute(
                text("SELECT deleted_at IS NOT NULL FROM scenes WHERE id=:p"), {"p": place}
            ).scalar_one()
        with engine.begin() as db:
            db.execute(text("UPDATE scenes SET deleted_at=NULL"))
        # 0043 is frozen as released, so 0044 guards the way down through it...
        with pytest.raises(RuntimeError, match="more than one visit"):
            command.downgrade(alembic_config, "0042_t5")
        # ...but stopping at 0043 loses nothing: it still has shared rooms.
        command.downgrade(alembic_config, "0043_places")
        monkeypatch.setenv("HEX_ALLOW_LOSSY_DOWNGRADE", "1")
        command.downgrade(alembic_config, "0042_t5")
        monkeypatch.delenv("HEX_ALLOW_LOSSY_DOWNGRADE")
        command.upgrade(alembic_config, "head")
        with engine.connect() as db:
            # The split rooms came back as visits, and the sync is installed again.
            assert db.execute(text("SELECT count(*) FROM scene_scans")).scalar_one() >= 2
            assert (
                db.execute(
                    text("SELECT count(*) FROM pg_trigger WHERE tgname='scenes_legacy_sync'")
                ).scalar_one()
                == 1
            )
    finally:
        monkeypatch.delenv("HEX_ALLOW_LOSSY_DOWNGRADE", raising=False)
        command.upgrade(alembic_config, "head")
        with engine.begin() as db:
            db.execute(text("TRUNCATE scenes CASCADE"))


def test_late_phone_sensor_and_visit_purge_survive_reconcile(conn: Connection) -> None:
    keys = {"place": uuid4(), "scan": uuid4(), "sensor": uuid4()}
    conn.execute(
        text("""
        INSERT INTO scenes (id,name,scan_id,created_at,version,phone_owned,keep_improving)
        VALUES (:place,'Late',:scan,now(),0,true,false)
    """),
        keys,
    )
    conn.execute(
        text("""
        INSERT INTO scene_sensors (id,scene_id,name,kind,simulated,retired,
                                   registered_at,calibration_version)
        VALUES (:sensor,:place,'Phone','phone',false,false,now(),0)
    """),
        keys,
    )
    conn.execute(text("SET CONSTRAINTS legacy_sensor_sync IMMEDIATE"))
    row = scan(conn, keys["scan"])
    assert row and row["sensor_id"] == keys["sensor"]
    conn.execute(text("DELETE FROM scene_scans WHERE id=:scan"), keys)
    conn.execute(text("SELECT hex_reconcile_legacy_scans()"))
    assert scan(conn, keys["scan"]) is None


def test_new_visit_keeps_its_sensor_in_a_legacy_room(conn: Connection) -> None:
    keys = {"place": uuid4(), "scan": uuid4(), "new": uuid4(), "sensor": uuid4()}
    conn.execute(
        text("""
        INSERT INTO scenes (id,name,scan_id,created_at,version,phone_owned,keep_improving)
        VALUES (:place,'Legacy',:scan,now(),0,true,false)
    """),
        keys,
    )
    conn.execute(
        text("""
        INSERT INTO scene_sensors (id,scene_id,name,kind,simulated,retired,
                                   registered_at,calibration_version)
        VALUES (:sensor,:place,'Phone','phone',false,false,now(),0)
    """),
        keys,
    )
    conn.execute(
        text("""
        INSERT INTO scene_scans (id,scene_id,sensor_id,started_at)
        VALUES (:new,:place,:sensor,now())
    """),
        keys,
    )
    conn.execute(text("SET CONSTRAINTS legacy_sensor_sync IMMEDIATE"))
    old = scan(conn, keys["scan"])
    assert old and old["sensor_id"] is None
