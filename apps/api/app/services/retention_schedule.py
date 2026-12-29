"""Run the deleted-place purge on its own, every few hours, from the always-on API.

A deleted place must leave every store without anyone remembering to run a script
(legal pack B2: one automatic delete covering every copy). The worker sleeps when idle,
so the API, which is always up, runs the pass. Every API machine runs the loop; a
Postgres advisory lock lets one pass run at a time, and the purge itself is idempotent,
so a pass that two machines both try is done once.

On in production only (`RETENTION_PURGE_EVERY_S`, default six hours; 0 turns it off).
The founder's own deleted places are kept until RETENTION_PURGE_FOUNDER is set: they were
deleted before this loop existed, when nothing removed a file on its own.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Sequence
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.models.account import FOUNDER_ACCOUNT_ID
from app.models.base import utcnow
from app.services import captures, draw, full_delete, guest_scans, place_retention, worker_wake
from app.storage import ObjectStorage, get_public_storage
from app.storage.factory import get_storage

log = logging.getLogger(__name__)

#: Any fixed bigint, distinct from the other advisory locks in app/services.
LOCK_KEY = 5_810_337_221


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
) -> dict[str, int] | None:
    """One pass. None when another machine holds the lock. Commits when write."""
    if not db.scalar(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": LOCK_KEY}):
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
    draw.expire(db, utcnow())
    counts["liveRounds"] = full_delete.purge_rounds(db, buckets)
    db.commit()
    if counts.get("waiting") or counts.get("builds"):
        # It cancels the remote calls of a stopped build, and drops a deleted one's files.
        worker_wake.after_purge()
    # Commits one locked batch. Needs the configured bucket to abort multiparts.
    counts["expiredUploads"] = captures.expire_stale_uploads(db, get_storage(), limit=10_000)
    return counts


def start(settings: Settings, sessions: Callable[[], Session]) -> threading.Event | None:
    """Start the loop on a daemon thread. Returns the event that stops it, or None if off."""
    every = settings.retention_purge_every_s
    if every <= 0 or not settings.is_production:
        return None
    keep = None if settings.retention_purge_founder else FOUNDER_ACCOUNT_ID
    stop = threading.Event()

    def loop() -> None:
        # The first pass waits one period too: a deploy that restarts often must not purge
        # more often than the setting says.
        while not stop.wait(every):
            try:
                with sessions() as db:
                    counts = sweep(
                        db,
                        stores(),
                        write=True,
                        keep_owner=keep,
                        people_hours=settings.live_people_retention_hours,
                    )
                if counts is not None:
                    log.info("retention purge: %s", counts)
            except Exception:
                # The next pass tries again; a store that cannot be reached is not fatal.
                log.exception("retention purge failed")

    threading.Thread(target=loop, name="retention-purge", daemon=True).start()
    return stop
