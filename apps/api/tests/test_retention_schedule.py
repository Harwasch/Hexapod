"""The automatic purge: off outside production, one pass at a time.

That a pass sweeps every store and writes a receipt is test_scan_lockdown's.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Scene
from app.models.account import FOUNDER_ACCOUNT_ID, GUEST_ACCOUNT_ID, Account, RetentionPass
from app.models.base import utcnow
from app.models.scene import SceneScan
from app.services import db_backup, full_delete, guest_scans, place_retention, retention_schedule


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


PERIOD = timedelta(hours=6)
PRODUCTION = Settings(APP_ENV="production", retention_purge_every_s=PERIOD.total_seconds())


def visitors_place(db: Session) -> Scene:
    """Nobody saved it, and its day is over."""
    place = Scene(
        name="My scan",
        owner_id=GUEST_ACCOUNT_ID,
        created_at=utcnow() - guest_scans.LIFETIME - timedelta(minutes=1),
    )
    db.add(place)
    db.commit()
    return place


def finished(db: Session, ago: timedelta) -> None:
    db.merge(RetentionPass(id=1, finished_at=utcnow() - ago, counts={}))
    db.commit()


@pytest.fixture
def opened(db: Session, monkeypatch: pytest.MonkeyPatch) -> Callable[[], Session]:
    monkeypatch.setattr(retention_schedule, "stores", list)
    # alembic's fileConfig, run by the engine fixture, disables every logger that exists.
    monkeypatch.setattr(retention_schedule.log, "disabled", False)
    return lambda: Session(bind=db.get_bind())


def test_a_restart_does_not_put_off_a_pass_that_is_due(
    db: Session, opened: Callable[[], Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deploys closer together than the period used to restart its clock every time."""
    monkeypatch.setattr(retention_schedule, "FIRST_LOOK_S", 0.0, raising=False)
    place = visitors_place(db).id
    stop = retention_schedule.start(PRODUCTION, opened)
    assert stop is not None
    try:
        until = time.monotonic() + 10
        while time.monotonic() < until:
            db.rollback()
            if db.scalar(select(Scene.id).where(Scene.id == place)) is None:
                return
            time.sleep(0.05)
        pytest.fail("the unsaved scan is still there")
    finally:
        stop.set()


def test_a_restart_soon_after_a_pass_waits_out_the_rest(
    db: Session, opened: Callable[[], Session]
) -> None:
    place = visitors_place(db).id
    finished(db, timedelta(hours=5))
    wait = retention_schedule.run_if_due(PRODUCTION, opened)
    assert 3500 < wait <= 3600
    db.expire_all()
    assert db.get(Scene, place) is not None


def test_a_finished_pass_is_remembered_and_logged(
    db: Session, opened: Callable[[], Session], caplog: pytest.LogCaptureFixture
) -> None:
    visitors_place(db)
    finished(db, PERIOD)
    with caplog.at_level(logging.INFO, logger="twin.retention"):
        wait = retention_schedule.run_if_due(PRODUCTION, opened)
    assert PERIOD.total_seconds() - 60 < wait <= PERIOD.total_seconds()
    db.expire_all()
    row = db.scalars(select(RetentionPass)).one()
    assert utcnow() - row.finished_at < timedelta(minutes=1)
    assert row.counts["guestPlaces"] == 1
    assert "'guestPlaces': 1" in caplog.text
    assert "overdue" not in caplog.text


def test_a_failed_pass_is_not_remembered_and_is_tried_again_soon(
    db: Session,
    opened: Callable[[], Session],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    place = visitors_place(db).id
    finished(db, timedelta(hours=13))
    before = retention_schedule.last_pass(db)
    db.rollback()

    def unreachable(*_: object, **__: object) -> dict[str, int]:
        raise OSError("the store cannot be reached")

    with monkeypatch.context() as broken:
        broken.setattr(place_retention, "purge", unreachable)
        assert retention_schedule.run_if_due(PRODUCTION, opened) == retention_schedule.RETRY_S
    assert "retention purge overdue: last finished 13.0 h ago" in caplog.text
    assert "retention purge failed" in caplog.text
    db.expire_all()
    assert retention_schedule.last_pass(db) == before
    assert db.get(Scene, place) is not None
    db.rollback()
    assert retention_schedule.run_if_due(PRODUCTION, opened) > retention_schedule.RETRY_S
    db.expire_all()
    assert db.get(Scene, place) is None


def test_the_second_machine_does_not_repeat_a_pass_just_finished(db: Session) -> None:
    """Both saw it was due. The lock came free only once the first had finished."""
    place = visitors_place(db).id
    finished(db, timedelta(seconds=5))
    assert retention_schedule.sweep(db, [], write=True, every=PERIOD) is None
    db.expire_all()
    assert db.get(Scene, place) is not None


def test_a_look_without_writing_leaves_the_clock_alone(db: Session) -> None:
    assert retention_schedule.sweep(db, [], write=False) is not None
    assert retention_schedule.last_pass(db) is None
