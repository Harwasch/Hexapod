"""The automatic purge: off outside production, one pass at a time.

That a pass sweeps every store and writes a receipt is test_scan_lockdown's.
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Scene
from app.models.account import FOUNDER_ACCOUNT_ID, Account
from app.models.base import utcnow
from app.models.scene import SceneScan
from app.services import db_backup, full_delete, place_retention, retention_schedule


def test_the_loop_runs_only_in_production() -> None:
    assert retention_schedule.start(Settings(APP_ENV="development"), lambda: None) is None  # type: ignore[arg-type,return-value]
    off = Settings(APP_ENV="production", retention_purge_every_s=0)
    assert retention_schedule.start(off, lambda: None) is None  # type: ignore[arg-type,return-value]
    on = Settings(APP_ENV="production", retention_purge_every_s=3600)
    stop = retention_schedule.start(on, lambda: None)  # type: ignore[arg-type,return-value]
    assert isinstance(stop, threading.Event)
    stop.set()


def test_a_pass_purges_a_place_past_its_window(db: Session) -> None:
    place = Scene(name="Old", deleted_at=utcnow() - place_retention.RETENTION - timedelta(hours=1))
    db.add(place)
    db.commit()
    counts = retention_schedule.sweep(db, [], write=True)
    assert counts is not None and counts["places"] >= 1
    assert db.get(Scene, place.id) is None


def test_the_founders_deleted_places_wait_for_their_say_so(db: Session) -> None:
    old = utcnow() - place_retention.RETENTION - timedelta(hours=1)
    customer = Account(principal_id="purge-customer")
    db.add(customer)
    db.flush()
    mine = Scene(name="Founder", deleted_at=old, owner_id=FOUNDER_ACCOUNT_ID)
    theirs = Scene(name="Customer", deleted_at=old, owner_id=customer.id)
    alive = Scene(name="Founder, one visit deleted", owner_id=FOUNDER_ACCOUNT_ID)
    db.add_all([mine, theirs, alive])
    db.flush()
    visit = SceneScan(scene_id=alive.id, started_at=old, stopped_at=old, deleted_at=old)
    db.add(visit)
    db.commit()
    retention_schedule.sweep(db, [], write=True, keep_owner=FOUNDER_ACCOUNT_ID)
    db.expire_all()
    assert db.get(Scene, theirs.id) is None
    assert db.get(Scene, mine.id) is not None
    assert db.get(SceneScan, visit.id) is not None


def test_a_second_pass_waits_while_one_holds_the_lock(db: Session) -> None:
    other = Session(bind=db.get_bind())
    try:
        other.execute(
            text("SELECT pg_advisory_xact_lock(:key)"), {"key": retention_schedule.LOCK_KEY}
        )
        assert retention_schedule.sweep(db, [], write=False) is None
    finally:
        other.rollback()
        other.close()
    assert retention_schedule.sweep(db, [], write=False) is not None


def test_a_receipt_never_promises_backups_clear_before_they_do() -> None:
    copies: list[db_backup.Copy] = []
    oldest = timedelta()
    for day in range(200):
        now = datetime(2026, 1, 1, 3, tzinfo=UTC) + timedelta(days=day)
        copies.append(db_backup.Copy(key=str(day), taken_at=now))
        for gone in db_backup.to_prune(copies):
            copies.remove(gone)
        oldest = max(oldest, now - min(c.taken_at for c in copies))
    assert oldest < full_delete.BACKUPS_KEEP
