"""Exercise the DDL and data copy against PostGIS, inside a rolled-back transaction."""

from importlib.util import module_from_spec, spec_from_file_location
from uuid import uuid4

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Engine, text


def test_place_round_trip(engine: Engine) -> None:
    spec = spec_from_file_location("places", "alembic/versions/0043_places.py")
    assert spec and spec.loader
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    with engine.connect() as db, Operations.context(MigrationContext.configure(db)):
        migration.downgrade()
        keys = dict(place=uuid4(), scan=uuid4(), sensor=uuid4(), other=uuid4())
        db.execute(
            text("""
        INSERT INTO scenes (id,name,scan_id,created_at,version,quality,phone_owned,keep_improving,stopped_at)
        VALUES (:place,'Room',:scan,now(),7,'fast',true,true,now()),(:other,'Empty',NULL,now(),0,NULL,false,false,NULL)
        """),
            keys,
        )
        db.execute(
            text("""
        INSERT INTO scene_sensors (id,scene_id,name,kind,simulated,retired,registered_at,calibration_version)
        VALUES (:sensor,:place,'iPhone','phone',false,false,now(),0)
        """),
            keys,
        )
        before = text("SELECT * FROM scenes WHERE id in (:place,:other) ORDER BY id")
        old = db.execute(before, keys).mappings().all()
        migration.upgrade()
        rows = (
            db.execute(
                text(
                    "SELECT * FROM scene_scans WHERE scene_id in (:place,:other) ORDER BY anonymous"
                ),
                keys,
            )
            .mappings()
            .all()
        )
        assert len(rows) == 2 and rows[1]["anonymous"]
        assert rows[0]["id"] == keys["scan"] and rows[0]["sensor_id"] == keys["sensor"]
        assert rows[0]["pose"] == [0, 0, 0, 0, 0, 0, 1]
        migration.downgrade()
        assert db.execute(before, keys).mappings().all() == old
        migration.upgrade()
