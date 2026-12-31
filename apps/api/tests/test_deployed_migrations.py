"""Released migrations are frozen, and later revisions upgrade real released data.

Production ran 0043_places as of commit 4fcaafce8 (2026-12-20). A database
stamped with a revision never runs that file again, so an edit to it reaches
fresh databases only. Change behaviour in a new forward revision instead.
"""

import hashlib
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.config import Config
from sqlalchemy import Connection, Engine, insert, text

from alembic import command
from app.models import Capture, CaptureKind

VERSIONS = Path(__file__).resolve().parents[1] / "alembic" / "versions"
LAST_RELEASED = "0043_places.py"
# sha256 of 0043_places.py at 4fcaafce8, the file production ran.
RELEASED_0043 = "9229b9df7f4a9b66d05000bb04657e61c8bf9c429f025f5f69d536d8e36a9677"
# sha256 over "name\0sha256\n" of every revision file up to and including 0043.
RELEASED_ALL = "8725975512ea209477acf5ca62997dea04fb423226ed7930ab73ead6413af202"


def released() -> list[Path]:
    return sorted(p for p in VERSIONS.glob("*.py") if p.name <= LAST_RELEASED)


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_released_0043_is_byte_identical_to_production() -> None:
    assert digest(VERSIONS / LAST_RELEASED) == RELEASED_0043, (
        "0043_places.py differs from the deployed file. Production will never run the "
        "change. Restore it with `git show 4fcaafce8:./alembic/versions/0043_places.py` "
        "and put the change in a later revision."
    )


def test_no_released_revision_changes() -> None:
    combined = hashlib.sha256(
        "".join(f"{p.name}\0{digest(p)}\n" for p in released()).encode()
    ).hexdigest()
    assert len(released()) == 47
    assert combined == RELEASED_ALL


@pytest.fixture
def at_released_0043(
    alembic_config: Config, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Engine]:
    # The shared test database may hold rows from other tests; they do not matter here.
    monkeypatch.setenv("HEX_ALLOW_LOSSY_DOWNGRADE", "1")
    command.downgrade(alembic_config, "0043_places")
    monkeypatch.delenv("HEX_ALLOW_LOSSY_DOWNGRADE")
    try:
        yield engine
    finally:
        command.upgrade(alembic_config, "head")
        with engine.begin() as db:
            db.execute(text("TRUNCATE scenes CASCADE"))


def visit(db: Connection, scan_id: object) -> dict[str, object] | None:
    row = db.execute(text("SELECT * FROM scene_scans WHERE id=:id"), {"id": scan_id})
    found = row.mappings().first()
    return dict(found) if found else None


def legacy_scene(db: Connection, **values: object) -> None:
    columns = {"created_at": "now()", "version": "0", "phone_owned": "true"}
    columns["keep_improving"] = "false"
    names = ["id", "name", *values.keys() - {"id", "name"}]
    db.execute(
        text(
            f"INSERT INTO scenes ({','.join(names + list(columns))})"
            f" VALUES ({','.join(':' + n for n in names)},{','.join(columns.values())})"
        ),
        values,
    )


def phone_sensor(db: Connection, sensor: object, place: object) -> None:
    db.execute(
        text("""
        INSERT INTO scene_sensors (id,scene_id,name,kind,simulated,retired,
                                   registered_at,calibration_version)
        VALUES (:sensor,:place,'Phone','phone',false,false,now(),0)
        """),
        {"sensor": sensor, "place": place},
    )


def test_released_0043_data_upgrades_to_head(
    alembic_config: Config, at_released_0043: Engine
) -> None:
    k = {name: uuid4() for name in ("room", "scan", "late", "late_scan", "sensor", "edited")}
    k.update(edited_scan=uuid4(), capture=uuid4(), late_capture=uuid4(), after=uuid4())
    k.update(after_scan=uuid4())
    with at_released_0043.begin() as db:
        assert db.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == (
            "0043_places"
        )
        # The released 0043 has no trigger: nothing mirrors an old writer.
        assert not db.execute(
            text("SELECT EXISTS (SELECT FROM pg_trigger WHERE tgname='scenes_legacy_sync')")
        ).scalar_one()
        for capture in ("capture", "late_capture"):
            db.execute(
                insert(Capture).values(
                    id=k[capture], slug=str(k[capture]), name="Archive", kind=CaptureKind.VIDEO
                )
            )
        # A visit the released code wrote itself: legacy columns stale, visit newer.
        legacy_scene(db, id=k["edited"], name="Edited", scan_id=k["edited_scan"], quality="fast")
        db.execute(
            text(
                "INSERT INTO scene_scans (id,scene_id,started_at,quality,stopped_at)"
                " VALUES (:edited_scan,:edited,now(),'max',NULL)"
            ),
            k,
        )
        # A visit the 0043 backfill could not have seen: an old 0042 machine
        # kept writing during the rollout, then registered its phone.
        legacy_scene(
            db, id=k["late"], name="During rollout", scan_id=k["late_scan"], quality="high"
        )
        db.execute(
            text("UPDATE scenes SET stopped_at=now(), capture_id=:late_capture WHERE id=:late"),
            k,
        )
        phone_sensor(db, k["sensor"], k["late"])
        assert visit(db, k["late_scan"]) is None

    command.upgrade(alembic_config, "head")

    with at_released_0043.begin() as db:
        late = visit(db, k["late_scan"])
        assert late is not None and late["scene_id"] == k["late"] and not late["anonymous"]
        assert late["quality"] == "high" and late["stopped_at"] is not None
        assert late["capture_id"] == k["late_capture"] and late["sensor_id"] == k["sensor"]
        # The repair fills gaps only. What the released code wrote stands.
        edited = visit(db, k["edited_scan"])
        assert edited is not None and edited["quality"] == "max" and edited["stopped_at"] is None
        assert db.execute(text("SELECT hex_reconcile_legacy_scans()")).scalar_one() == 0
        # From now on the trigger mirrors an old writer as it happens.
        legacy_scene(db, id=k["after"], name="After", scan_id=k["after_scan"])
        after = visit(db, k["after_scan"])
        assert after is not None and after["scene_id"] == k["after"]
        # Places from before 0061 keep their switch; an old writer's new place starts off.
        enabled = {
            row[0]: row[1] for row in db.execute(text("SELECT id, agent_enabled FROM scenes"))
        }
        assert enabled.pop(k["after"]) is False
        assert all(enabled.values())
        assert db.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == (
            "0090_scan_request_videos"
        )
        db.execute(text("SELECT heartbeat FROM draw_views LIMIT 0"))
