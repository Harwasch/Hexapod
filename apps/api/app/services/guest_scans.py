"""A visitor scans first and signs up afterwards.

`POST /guest-scans` makes one empty place owned by the shared guest account
(GUEST_ACCOUNT_ID) and answers a place key for it: the only way in, held by the visitor's
browser. With it they join as a camera, watch the quick 3D appear and store the recording.
Nobody else can list or open the place, and the guest account itself never signs in.

Signing up claims the place: it, its uploads and its unstarted build move to the new
owner, and every guest key for it stops working. What nobody claims within LIFETIME is
deleted by the retention pass, files included.

The detailed build starts only on a claim, so a visitor costs us the live GPU and nothing
more. Brakes: a bucket per network (ratelimit.GUEST_SCANS), GUEST_SCANS_PER_DAY scans that
reach the GPU, MAX_PLACES_PER_DAY empty places, the live GPU's own daily budget, and what
one place may store (MAX_RECORDINGS, MAX_FILES, MAX_BYTES).
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from fastapi import BackgroundTasks
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Capture, CaptureFile
from app.models.account import (
    FOUNDER_ACCOUNT_ID,
    GUEST_ACCOUNT_ID,
    Account,
    PlaceKey,
    UsageEvent,
)
from app.models.base import utcnow
from app.models.enums import UploadStatus
from app.models.scene import Scene, SceneScan, Sensor
from app.services import audit, browser_scan, place_keys, place_retention, usage
from app.services import tenant_totals as totals
from app.services.errors import ConflictError, InvalidInputError, NotFoundError
from app.services.ratelimit import RateLimited

#: How long an unclaimed scan is kept, and its key works.
LIFETIME = timedelta(hours=24)
#: A place nobody has scanned yet stops taking a camera after this.
JOIN_WITHIN = timedelta(hours=2)
#: How long the page that made a scan can still show it once an account has it.
WATCH_AFTER = timedelta(hours=1)
#: Places cost a row each. A script opening the page must not fill the table.
MAX_PLACES_PER_DAY = 1000
#: What one unclaimed place may store. The page stops at 3 minutes, about 360 MB, and a retry
#: starts a new recording, so a real visitor stays far below these.
MAX_RECORDINGS = 20
MAX_FILES = 2 * MAX_RECORDINGS
MAX_BYTES = 4 * 1000**3
DAY = timedelta(hours=24)

CAMERA = "sensor:publish"
VIEW = "place:view"
LINK = "camera:link"


def used_today(db: Session) -> int:
    if totals.scoped(db):
        return totals.total(db, "guest", who=GUEST_ACCOUNT_ID)
    return (
        db.scalar(
            select(func.count()).where(
                UsageEvent.owner_id == GUEST_ACCOUNT_ID,
                UsageEvent.kind == "scan",
                UsageEvent.at > utcnow() - DAY,
            )
        )
        or 0
    )


def _full(db: Session, settings: Settings) -> bool:
    return used_today(db) >= settings.guest_scans_per_day


def create(db: Session, settings: Settings) -> tuple[Scene, PlaceKey, str]:
    if not settings.guest_scans:
        raise NotFoundError("guest scan", "new")
    made = db.scalar(
        select(func.count()).where(
            Scene.owner_id == GUEST_ACCOUNT_ID, Scene.created_at > utcnow() - DAY
        )
    )
    if _full(db, settings) or (made or 0) >= MAX_PLACES_PER_DAY:
        raise RateLimited(3600)
    # Phone-owned, so its code can bring in the iPhone app.
    place = Scene(id=uuid.uuid4(), name="My scan", phone_owned=True, owner_id=GUEST_ACCOUNT_ID)
    db.add(place)
    db.flush()
    row, key = place_keys.issue(
        db,
        owner_id=GUEST_ACCOUNT_ID,
        scene_id=place.id,
        label="Visitor",
        scopes=[CAMERA, VIEW, LINK],
        ttl=LIFETIME,
    )
    return place, row, key


def admit_camera(db: Session, settings: Settings, place: Scene) -> None:
    """Count a visitor's scan once, when its first camera joins and the GPU may start."""
    if place.owner_id != GUEST_ACCOUNT_ID:
        return
    if db.scalar(select(Sensor.id).where(Sensor.scene_id == place.id).limit(1)):
        return
    if utcnow() - place.created_at > JOIN_WITHIN:
        raise NotFoundError("guest scan", place.id)
    # The account row is the queue: two visitors cannot both take the day's last scan.
    db.get(Account, GUEST_ACCOUNT_ID, with_for_update=True)
    if _full(db, settings):
        raise RateLimited(3600)
    db.add(UsageEvent(owner_id=GUEST_ACCOUNT_ID, kind="scan"))


def admit_recording(db: Session, place: Scene) -> None:
    """Refuse one recording too many. Locks the place, so two requests cannot share a slot."""
    db.refresh(place, with_for_update=True)
    if place.owner_id != GUEST_ACCOUNT_ID:
        return
    made = select(func.count()).select_from(browser_scan.recordings_of(place.id).subquery())
    if (db.scalar(made) or 0) >= MAX_RECORDINGS:
        raise ConflictError("This scan has as many recordings as a visitor can store")


def admit_file(db: Session, capture_id: uuid.UUID, size: int | None) -> None:
    """Refuse a file past what a visitor's place may store. Every size is promised up front;
    captures.complete_file throws away a file that turns out larger."""
    capture = db.get(Capture, capture_id)
    if capture is None or capture.owner_id != GUEST_ACCOUNT_ID:
        return
    place_id = uuid.UUID(str(capture.metadata_["sceneId"]))
    db.get(Scene, place_id, with_for_update=True, populate_existing=True)
    db.refresh(capture)
    if capture.owner_id != GUEST_ACCOUNT_ID:  # claimed while we waited
        return
    if size is None:
        raise InvalidInputError("A visitor's file must say its size")
    captures = browser_scan.recordings_of(place_id).with_only_columns(Capture.id)
    files = db.execute(
        select(CaptureFile.status, CaptureFile.bytes).where(CaptureFile.capture_id.in_(captures))
    ).all()
    held = sum(row.bytes or 0 for row in files if row.status is not UploadStatus.ABORTED)
    if len(files) >= MAX_FILES or held + size > MAX_BYTES:
        raise ConflictError("This scan is as large as a visitor can store")


def claim(
    db: Session,
    settings: Settings,
    place: Scene,
    owner_id: uuid.UUID,
    background: BackgroundTasks | None = None,
) -> None:
    """Give a guest place, locked by the caller, to an account. Its detailed build starts."""
    if place.owner_id != GUEST_ACCOUNT_ID:
        raise NotFoundError("guest scan", place.id)
    if owner_id != FOUNDER_ACCOUNT_ID:
        usage.admit_new_place(db, settings, owner_id)
    if settings.billing != "off" and owner_id != FOUNDER_ACCOUNT_ID:
        usage.spend(db, settings, owner_id, "scan")
    place.owner_id = owner_id
    actor = db.info.get("audit") if settings.organizations else None
    person = actor["actor_id"] if actor and actor["actor_kind"] == "person" else None
    for capture in db.scalars(browser_scan.recordings_of(place.id)):
        capture.owner_id = owner_id
        if person:
            capture.build_person_id = person
    if settings.billing != "off":
        db.flush()
        usage.admit_storage(db, owner_id, 0)
    # Every camera key ends. The page that made the place may be the computer showing the scan
    # while a phone claims it, so its own key goes on watching, and only that, for a while.
    now = utcnow()
    for row in db.scalars(
        select(PlaceKey).where(PlaceKey.scene_id == place.id, PlaceKey.revoked_at.is_(None))
    ):
        if LINK in row.scopes:
            audit.record(db, owner_id, "key.changed", row.id)
            if person:
                row.issued_by = person
                row.service_issued = False
            elif settings.organizations:
                row.service_issued = True
            row.scopes, row.owner_id = [VIEW], owner_id
            row.expires_at = min(row.expires_at, now + WATCH_AFTER)
        else:
            audit.record(db, owner_id, "key.revoked", row.id)
            row.revoked_at = now
    db.flush()
    if background is None:
        return
    waiting = select(SceneScan).where(
        SceneScan.scene_id == place.id,
        SceneScan.capture_id.is_not(None),
        SceneScan.build_job_id.is_(None),
        SceneScan.method != browser_scan.UPLOADING,  # its build starts when it is stored
    )
    for scan in db.scalars(waiting):
        browser_scan.start_build(db, settings, place, scan, background)


def expire(db: Session, *, write: bool) -> int:
    """Mark what nobody claimed as deleted long enough ago for this same pass to purge it."""
    now = utcnow()
    old = select(Scene).where(
        Scene.owner_id == GUEST_ACCOUNT_ID,
        Scene.deleted_at.is_(None),
        Scene.created_at < now - LIFETIME,
    )
    # A claim holds its place's lock; that place is no longer a guest's afterwards.
    places = list(db.scalars(old.with_for_update(skip_locked=True) if write else old))
    if write:
        for place in places:
            place_retention.delete_place(
                db, place, now - place_retention.RETENTION - timedelta(seconds=1)
            )
        db.flush()
    return len(places)
