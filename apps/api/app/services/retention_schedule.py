"""Run the deleted-place purge on its own, every few hours, from the always-on API.

A deleted place must leave every store without anyone remembering to run a script
(legal pack B2: one automatic delete covering every copy). The worker sleeps when idle,
so the API, which is always up, runs the pass. Every API machine runs the loop; a
Postgres advisory lock lets one pass run at a time, and the purge itself is idempotent,
so a pass that two machines both try is done once.

When a pass is due comes from the last finished one, kept in the database (RetentionPass),
never from when this process started: on a day of many deploys a clock that starts with the
process never runs out, and nothing is erased. One read at start tells the loop how long to
sleep, so it does not keep the database awake.

On in production only (`RETENTION_PURGE_EVERY_S`, default six hours; 0 turns it off).
The founder's own deleted places are kept until RETENTION_PURGE_FOUNDER is set: they were
deleted before this loop existed, when nothing removed a file on its own.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.models.account import FOUNDER_ACCOUNT_ID, RetentionPass
from app.models.base import utcnow
from app.services import captures, draw, full_delete, guest_scans, place_retention, worker_wake
from app.storage import ObjectStorage, get_public_storage
from app.storage.factory import get_storage

#: Under "twin", the only name whose INFO lines reach production's log (app/observability.py).
log = logging.getLogger("twin.retention")

#: Any fixed bigint, distinct from the other advisory locks in app/services.
LOCK_KEY = 5_810_337_221
#: The first look after a start. A deploy is busy enough.
FIRST_LOOK_S = 60.0
#: After a failed pass, or while another machine holds the lock.
RETRY_S = 900.0
#: A pass this many periods late is an error in the log, not a line nobody reads.
OVERDUE = 2


def stores() -> list[ObjectStorage]:
    """Both buckets: a purged place's raw uploads are private, its published tiles public."""
    found = [get_storage()]
    public = get_public_storage()
    if public is not found[0]:
        found.append(public)
    return found


def sweep(
    db: Session,
    buckets: Sequence[ObjectStorage],
    *,
    write: bool,
    keep_owner: UUID | None = None,
    people_hours: float | None = None,
    every: timedelta | None = None,
) -> dict[str, int] | None:
    """One pass. None when another machine holds the lock, or finished one less than `every`
    ago. Commits when write."""
    if not db.scalar(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": LOCK_KEY}):
        db.rollback()
        return None
    # Read under the lock: the machine that held it may have finished the pass just now.
    if every is not None and (last := last_pass(db)) and utcnow() - last < every:
        db.rollback()
        return None
    guests = guest_scans.expire(db, write=write)
    counts = place_retention.purge(db, write=write, stores=buckets, keep_owner=keep_owner)
    counts["guestPlaces"] = guests
    hours = get_settings().live_people_retention_hours if people_hours is None else people_hours
    counts["peopleRows"] = place_retention.expire_people(db, hours, write=write)
    if not write:
        db.rollback()
        return counts
    from app.services import recent_signin

    recent_signin.expire(db)
    counts.update(full_delete.expire_raw(db, get_settings(), buckets, utcnow()))
    draw.expire(db, utcnow())
    counts["liveRounds"] = full_delete.purge_rounds(db, buckets, failures=counts)
    done = {"finished_at": utcnow(), "counts": counts}
    db.execute(
        insert(RetentionPass)
        .values(id=1, **done)
        .on_conflict_do_update(index_elements=[RetentionPass.id], set_=done)
    )
    db.commit()
    from app.services import billing
    from app.services.stripe import StripeClient

    settings = get_settings()
    if settings.organizations:
        from app.services import invite_mail

        try:
            invite_mail.retry_ownership(db, settings, invite_mail.configured(settings))
        except Exception:
            db.rollback()
            log.warning("Ownership notice pending")
    full_delete.drain_storage(db, buckets)
    if settings.billing != "off":
        db.info["billing"] = settings
        billing.retry_renewals(db, settings, StripeClient(settings))
        if settings.staff_login:
            from app.services import adjustments

            adjustments.retry(db, settings, StripeClient(settings))
    if not get_settings().rights:
        # A rollback leaves only notices for deletions already requested.
        from app.services import account_deletion

        while account_deletion.deliver(db, get_settings(), draining=True):
            pass
    if counts.get("waiting") or counts.get("builds"):
        # It cancels the remote calls of a stopped build, and drops a deleted one's files.
        worker_wake.after_purge()
    # Commits one locked batch. Needs the configured bucket to abort multiparts.
    counts["expiredUploads"] = captures.expire_stale_uploads(db, get_storage(), limit=10_000)
    if settings.billing != "off":
        from app.services import usage

        try:
            usage.measure_generated(db, settings, buckets)
            db.commit()
        except Exception:
            db.rollback()
            log.error("Generated storage measurement failed")
    return counts


def last_pass(db: Session) -> datetime | None:
    return db.scalar(select(RetentionPass.finished_at))


def _left(db: Session, every: timedelta) -> float:
    """Seconds until the next pass is due. 0 when it is due now, or none ever finished."""
    last = last_pass(db)
    if last is None:
        return 0.0
    late = utcnow() - last
    if late > OVERDUE * every:
        log.error("retention purge overdue: last finished %.1f h ago", late.total_seconds() / 3600)
    return max(0.0, (every - late).total_seconds())


def run_if_due(settings: Settings, sessions: Callable[[], Session]) -> float:
    """Run the pass if it is due. Returns the seconds to wait before looking again."""
    every = timedelta(seconds=settings.retention_purge_every_s)
    keep = None if settings.retention_purge_founder else FOUNDER_ACCOUNT_ID
    try:
        with sessions() as db:
            if left := _left(db, every):
                return left
            db.rollback()
            counts = sweep(
                db,
                stores(),
                write=True,
                keep_owner=keep,
                people_hours=settings.live_people_retention_hours,
                every=every,
            )
            if counts is None:
                # Another machine is at it, or was a moment ago.
                return RETRY_S
            log.info("retention purge: %s", counts)
            return _left(db, every)
    except Exception:
        # Tried again soon; a store that cannot be reached is not fatal.
        log.exception("retention purge failed")
        return RETRY_S


def start(settings: Settings, sessions: Callable[[], Session]) -> threading.Event | None:
    """Start the loop on a daemon thread. Returns the event that stops it, or None if off."""
    if settings.retention_purge_every_s <= 0 or not settings.is_production:
        return None
    stop = threading.Event()

    def loop() -> None:
        wait = FIRST_LOOK_S
        while not stop.wait(wait):
            wait = run_if_due(settings, sessions)

    threading.Thread(target=loop, name="retention-purge", daemon=True).start()
    return stop


def start_privacy(settings: Settings, sessions: Callable[[], Session]) -> threading.Event | None:
    """Notice delivery and ZIP compilation cannot wait for the next six-hour purge."""
    if not settings.rights or not settings.is_production:
        return None
    from app.services import account_deletion, data_export

    stop = threading.Event()

    def deliver() -> bool:
        with sessions() as db:
            return account_deletion.deliver(db, settings)

    def compile_next() -> bool:
        with sessions() as db:
            return data_export.work(db, settings, stores())

    def poll(run: Callable[[], bool]) -> None:
        while not stop.is_set():
            try:
                if run():
                    continue
            except Exception:
                log.error("Privacy worker unavailable. Will retry.")
            stop.wait(60)

    for run in (deliver, compile_next):
        threading.Thread(target=poll, args=(run,), name=run.__name__, daemon=True).start()
    return stop
