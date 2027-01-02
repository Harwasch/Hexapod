"""Exercise the DDL and data copy against PostGIS, inside a rolled-back transaction."""

from importlib.util import module_from_spec, spec_from_file_location
from types import ModuleType
from unittest.mock import Mock
from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Engine, insert, text

from app.models import Capture, CaptureKind, Job


def load(path: str) -> ModuleType:
    spec = spec_from_file_location(path.rsplit("/", 1)[-1].removesuffix(".py"), path)
    assert spec and spec.loader
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Places:
    """0043 as deployed, plus the legacy sync and downgrade guard that 0044 adds."""

    def __init__(self) -> None:
        self.places = load("alembic/versions/0043_places.py")
        self.live = load("alembic/versions/0044_live_r13.py")
        # 0054's tables reference scene_scans, which 0043's downgrade drops and rebuilds.
        self.scenes = load("alembic/versions/0054_place_scenes.py")

    def upgrade(self) -> None:
        self.places.upgrade()
        self.live.upgrade()
        self.scenes.upgrade()

    def downgrade(self) -> None:
        self.scenes.downgrade()
        self.live.downgrade()
        self.places.downgrade()


def test_downgrade_excludes_writers_before_reading_lossy_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("HEX_ALLOW_LOSSY_DOWNGRADE", raising=False)
    live = Places().live
    bind = Mock()
    monkeypatch.setattr(live.op, "get_bind", lambda: bind)
    bind.execute.return_value.scalar.return_value = True
    with pytest.raises(RuntimeError, match="soft-deleted"):
        live.downgrade()
    statements = [" ".join(str(call.args[0]).split()) for call in bind.execute.call_args_list]
    assert statements[0] == (
        "LOCK TABLE scenes, scene_scans, scene_sensors, capture_devices IN ACCESS EXCLUSIVE MODE"
    )
    assert statements[1].startswith("SELECT EXISTS")
    assert not any("DROP" in statement for statement in statements)


def test_place_round_trip(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HEX_ALLOW_LOSSY_DOWNGRADE", raising=False)
    migration = Places()
    with engine.connect() as db, Operations.context(MigrationContext.configure(db)):
        load("alembic/versions/0083_shared_guard.py").downgrade()
        migration.downgrade()
        keys = dict(
            place=uuid4(), scan=uuid4(), sensor=uuid4(), other=uuid4(), capture=uuid4(), job=uuid4()
        )
        db.execute(
            insert(Capture).values(
                id=keys["capture"],
                slug=str(keys["capture"]),
                name="Archive",
                kind=CaptureKind.VIDEO,
            )
        )
        db.execute(
            insert(Job).values(
                id=keys["job"],
                capture_id=keys["capture"],
                recipe="photo-reconstruct",
                recipe_version="1",
            )
        )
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
        db.execute(
            text(
                "UPDATE scenes SET capture_id=:capture,build_job_id=:job,quality='max' WHERE id=:place"
            ),
            keys,
        )
        before = text("SELECT * FROM scenes WHERE id in (:place,:other) ORDER BY id")
        old = db.execute(before, keys).mappings().all()
        migration.upgrade()
        # During the rolling release the previous ORM still selects these columns.
        legacy = {"scan_id", "stopped_at", "quality", "build_job_id", "capture_id"}
        nullable = db.scalars(
            text("""
            SELECT column_name FROM information_schema.columns
            WHERE table_schema=current_schema() AND table_name='scenes' AND is_nullable='YES'
            """)
        )
        assert legacy <= set(nullable)
        for row, original in zip(db.execute(before, keys).mappings(), old, strict=True):
            assert all(row[field] == original[field] for field in legacy)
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
        assert rows[0]["capture_id"] == keys["capture"] and rows[0]["build_job_id"] == keys["job"]
        assert rows[0]["pose"] == [0, 0, 0, 0, 0, 0, 1]
        migration.downgrade()
        assert db.execute(before, keys).mappings().all() == old
        migration.upgrade()
        keys.update(extra=uuid4(), phone=uuid4())
        db.execute(
            text("""
        INSERT INTO scene_sensors (id,scene_id,name,kind,simulated,retired,registered_at,calibration_version)
        VALUES (:phone,:place,'Second','phone',false,false,now(),0)
        """),
            keys,
        )
        db.execute(
            text("""
        INSERT INTO scene_scans(id,scene_id,sensor_id,started_at,quality)
        VALUES (:extra,:place,:phone,now()+interval '1 minute','max')
        """),
            keys,
        )
        # A shared room cannot be expressed before 0043. Refuse unless accepted.
        with pytest.raises(RuntimeError, match="more than one visit"):
            migration.downgrade()
        monkeypatch.setenv("HEX_ALLOW_LOSSY_DOWNGRADE", "1")
        migration.downgrade()
        assert db.execute(before, keys).mappings().all() == old
        assert (
            db.execute(
                text("""
          SELECT s.quality FROM scenes s JOIN scene_sensors p ON p.scene_id=s.id
          WHERE s.scan_id=:extra AND p.id=:phone AND s.id<>:place
        """),
                keys,
            ).scalar_one()
            == "max"
        )
        migration.upgrade()
        assert (
            db.execute(text("SELECT sensor_id FROM scene_scans WHERE id=:extra"), keys).scalar_one()
            == keys["phone"]
        )
        # An operator can move the original archive while the legacy columns
        # still point at it. Rollback must not duplicate either unique ID.
        db.execute(text("UPDATE scene_scans SET scene_id=:other WHERE id=:scan"), keys)
        # A machine still on 0042 can also create a scene after the backfill.
        keys.update(late=uuid4(), late_scan=uuid4())
        db.execute(
            text("""
            INSERT INTO scenes (id,name,scan_id,created_at,version)
            VALUES (:late,'During rollout',:late_scan,now(),0)
            """),
            keys,
        )
        # The trigger mirrored the old writer's visit as it happened.
        assert (
            db.execute(
                text("SELECT scene_id FROM scene_scans WHERE id=:late_scan"), keys
            ).scalar_one()
            == keys["late"]
        )
        migration.downgrade()
        assert (
            db.execute(text("SELECT scan_id FROM scenes WHERE id=:late"), keys).scalar_one()
            == keys["late_scan"]
        )
        assert (
            db.execute(
                text("SELECT id FROM scenes WHERE scan_id=:scan AND capture_id=:capture"), keys
            ).scalar_one()
            != keys["place"]
        )
        assert (
            db.execute(text("SELECT quality FROM scenes WHERE id=:place"), keys).scalar_one()
            is None
        )


def test_pairing_downgrade_excludes_issuers_before_checking_expiry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("HEX_ALLOW_LOSSY_DOWNGRADE", raising=False)
    migration = load("alembic/versions/0047_place_pairings.py")
    operations = Mock()
    monkeypatch.setattr(migration, "op", operations)
    operations.get_bind.return_value.scalar.return_value = True
    with pytest.raises(RuntimeError, match="live pairing codes"):
        migration.downgrade()
    assert operations.mock_calls[0].args == ("LOCK TABLE place_pairings IN ACCESS EXCLUSIVE MODE",)
    operations.execute.assert_called_once()


def test_bridge_round_trip_preserves_only_phone_codes(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("HEX_ALLOW_LOSSY_DOWNGRADE", raising=False)
    migration = load("alembic/versions/0049_tapo_bridge.py")
    ids = {"place": uuid4(), "phone": uuid4(), "bridge": uuid4(), "later": uuid4()}
    with engine.connect() as db, Operations.context(MigrationContext.configure(db)):
        load("alembic/versions/0063_bridge_requests.py").downgrade()
        migration.downgrade()
        db.execute(
            text("""
            INSERT INTO scenes (id,name,created_at,version,phone_owned,keep_improving)
            VALUES (:place,'Room',now(),0,true,false)
            """),
            ids,
        )
        phone = text("""
            INSERT INTO place_pairings (id,scene_id,code_hash,expires_at)
            VALUES (:phone,:place,:hash,now()+interval '10 minutes')
        """)
        db.execute(phone, dict(ids, hash="a" * 64))
        rows = text("SELECT * FROM place_pairings WHERE scene_id=:place ORDER BY code_hash")
        original = db.execute(rows, ids).one()
        migration.upgrade()
        # An old writer still gets the phone default during rollout.
        db.execute(phone, dict(ids, phone=ids["later"], hash="b" * 64))
        assert [row.kind for row in db.execute(rows, ids)] == ["phone", "phone"]
        db.execute(
            text("""
            INSERT INTO place_pairings (id,scene_id,code_hash,expires_at,kind)
            VALUES (:bridge,:place,'bridge',now()+interval '3 minutes','bridge')
            """),
            ids,
        )
        with pytest.raises(RuntimeError, match="live bridge"):
            migration.downgrade()
        monkeypatch.setenv("HEX_ALLOW_LOSSY_DOWNGRADE", "1")
        migration.downgrade()
        before, later = db.execute(rows, ids).all()
        assert before == original and later.id == ids["later"]
        migration.upgrade()
        assert [row.kind for row in db.execute(rows, ids)] == ["phone", "phone"]


def test_device_request_upgrade_with_existing_codes(engine: Engine) -> None:
    migration = load("alembic/versions/0063_bridge_requests.py")
    with engine.connect() as db, Operations.context(MigrationContext.configure(db)):
        migration.downgrade()
        place = uuid4()
        db.execute(
            text("INSERT INTO scenes (id,name,created_at,version) VALUES (:id,'Room',now(),0)"),
            dict(id=place),
        )
        for kind in ("bridge", "phone"):
            db.execute(
                text(
                    "INSERT INTO place_pairings (id,scene_id,code_hash,kind,expires_at) "
                    "VALUES (:id,:place,:kind,:kind,now()+interval '1 minute')"
                ),
                dict(id=uuid4(), place=place, kind=kind),
            )
        rows = text("SELECT id,scene_id,code_hash,kind,expires_at FROM place_pairings ORDER BY id")
        original = db.execute(rows).all()
        migration.upgrade()
        assert db.execute(rows).all() == original
        assert db.scalar(
            text(
                "SELECT count(*) FROM place_pairings WHERE requester_hash IS NULL AND request_hash IS NULL"
            )
        ) == len(original)
        db.execute(
            text("""
            INSERT INTO place_pairings(id,kind,code_hash,request_hash,requester_hash,computer,word,expires_at)
            VALUES (:id,'bridge','poll','request','network','Simulated','Pine-123',now()+interval '2 minutes')
        """),
            dict(id=uuid4()),
        )
        migration.downgrade()
        assert db.execute(rows).all() == original
        columns = {
            row.column_name: row.is_nullable
            for row in db.execute(
                text("""
                SELECT column_name, is_nullable FROM information_schema.columns
                WHERE table_schema = current_schema() AND table_name = 'place_pairings'
            """)
            )
        }
        assert columns["scene_id"] == "NO"
        assert not {"request_hash", "requester_hash", "computer", "word"} & columns.keys()
