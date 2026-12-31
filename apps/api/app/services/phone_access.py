"""Shared phone origin, ownership and daily creation budget (all keys share a scope)."""

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import Request
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Capture, CaptureDevice, Site
from app.models.scene import Scene, SceneScan
from app.services import epochs
from app.services import tenant_totals as totals
from app.services.errors import ConflictError, NotFoundError, UnauthorizedError

ORIGIN = "phone-key"


def require_explicit_refine(request: Request, settings: Settings) -> None:
    """Legacy clients auto-call process after upload; refuse those paid requests."""
    if request.headers.get("X-Hex-Refine") != "1":
        raise ConflictError("Update the app to refine in the cloud")


def capture(db: Session, capture_id: uuid.UUID) -> Capture:
    row = db.get(Capture, capture_id)
    if row is None or (row.metadata_ or {}).get("origin") != ORIGIN:
        raise UnauthorizedError("That phone key is not right.")
    return row


def controlled_capture(db: Session, capture_id: uuid.UUID, device: str | None) -> Capture:
    """A phone-origin capture this installation may control.

    A bundle bound to an installation (`capture_devices`) answers 404 to every
    other one, including a request with no `X-Hex-Phone-Instance`: the shared
    key plus a known capture UUID must not resume, restart, complete or queue
    another phone's upload. Unbound (legacy) bundles keep the origin-only rule.
    """
    row = capture(db, capture_id)
    check_bound(db, row.id, device)
    return row


def check_bound(db: Session, capture_id: uuid.UUID, device: str | None) -> None:
    bound = db.scalar(
        select(CaptureDevice.device_hash).where(CaptureDevice.capture_id == capture_id)
    )
    if bound is not None and bound != device:
        raise NotFoundError("capture", capture_id)


def site(db: Session, site_id: uuid.UUID) -> None:
    # Reads may reach a site a phone capture belongs to. Creation/processing has the
    # stricter existing phone.py rule: only join a site originally made by a phone.
    owned = db.scalar(
        select(Capture.id)
        .where(Capture.site_id == site_id, Capture.metadata_["origin"].as_string() == ORIGIN)
        .limit(1)
    )
    if owned is None:
        raise UnauthorizedError("That phone key is not right.")


def creation_budget(db: Session, settings: Settings, *, starting_scene: bool = False) -> None:
    # Serialize phone entry points until their creation commits, so concurrent
    # first requests cannot exceed the shared rolling daily limit.
    db.execute(text("SELECT pg_advisory_xact_lock(7241923401)"))
    now = datetime.now(tz=UTC)
    since = now - timedelta(hours=24)
    recent = (
        totals.total(db, "phone", now=now)
        if totals.scoped(db)
        else db.scalar(
            select(func.count(Capture.id)).where(
                Capture.metadata_["origin"].as_string() == ORIGIN, Capture.created_at >= since
            )
        )
    )
    used = recent or 0
    if starting_scene:
        # A stream can start without ever uploading. Count those starts for
        # room admission only. Raw uploads keep their existing budget, and
        # a linked archive counts once through the capture query above.
        used += (
            totals.total(db, "rooms", now=now)
            if totals.scoped(db)
            else (
                db.scalar(
                    select(func.count(SceneScan.id))
                    .join(Scene)
                    .where(
                        Scene.phone_owned,
                        SceneScan.capture_id.is_(None),
                        SceneScan.started_at >= since,
                        # A visit that named an existing place is not a new room.
                        ~SceneScan.joined,
                    )
                )
                or 0
            )
        )
    if used >= settings.api_phone_daily_captures:
        raise ConflictError(
            f"The phone key has started {settings.api_phone_daily_captures} captures in "
            "the last 24 hours, which is its limit. Try again later."
        )


def check_join_site(db: Session, site_id: uuid.UUID) -> None:
    """The phone key may name only a site a phone capture made (decision D3's `siteId`).

    The key is a weak shared credential that reaches only what it created. Naming a site
    makes the capture that site's next epoch: on a site with no frame yet (every seeded,
    catalog or hand-made one) its run would fix the frame where the phone happens to be,
    add a default-visible splat, grow the boundary and take the thumbnail. So a site the
    key did not make -- seeded, catalog, hand-made, or made by a desktop upload -- is
    refused here; the write-token route (`POST /captures`) can still name any site.
    """
    site = db.get(Site, site_id)
    if site is None:
        raise NotFoundError("site", site_id)
    made_by = (site.metadata_ or {}).get("captureId")
    maker = None
    if isinstance(made_by, str):
        try:
            maker = db.get(Capture, uuid.UUID(made_by))
        except ValueError:
            maker = None
    if maker is None or (maker.metadata_ or {}).get("origin") != ORIGIN:
        raise ConflictError(
            "A phone capture can join only a site a phone capture made. Start a new site, "
            "or add this capture to that site from the console.",
            code="site_not_phone",
        )


def check_scan_run(db: Session, place: Scene | None, capture_id: uuid.UUID) -> None:
    """Before a run of a scan's archive: hold a phone place to the phone key's rules.

    They are for what the phone key uploaded. A person signed in on the phone uploads as
    themselves, with no origin, and the gate has already checked that the place and the
    capture are theirs; epochs.requested_site keeps their run to their own sites.
    """
    if place is None or not place.phone_owned:
        return
    row = db.get(Capture, capture_id)
    signed_in = row is not None and not (row.metadata_ or {}).get("origin")
    if row is not None and signed_in and row.owner_id == place.owner_id:
        return
    check_run(db, capture(db, capture_id))


def check_run(db: Session, capture: Capture) -> None:
    """A run the phone key starts goes into a site the key may still join.

    A re-run of an epoch goes into that epoch's site, a capture the console put on a site
    into that site, and one that named a site at creation into the named one. Each is held
    to the rule its first join was (`check_join_site`) every time the key starts a run,
    since what made it allowed can change: a site's metadata is replaced by PATCH, and the
    console may move a phone capture onto any site. The write-token routes are not limited.
    """
    epoch = epochs.epoch_of_capture(db, capture.id)
    if epoch is not None:
        site_id: uuid.UUID | None = epoch.site_id
    elif capture.site_id is not None:
        site_id = capture.site_id
    else:
        named = epochs.requested_site(db, capture)
        site_id = named.id if named is not None else None
    if site_id is not None:
        check_join_site(db, site_id)
