"""Soft deletion of places and visits: hidden at once, restorable, purged later.

Deleting never rewrites the append-only revision log. A deleted visit's rows
stay in place with their stable ids and are filtered from every read (see
scene_history.hidden_publishers and scenes.scene). Restoring clears the
mark. Only `purge` removes rows, and only after RETENTION.
"""

import logging
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import and_, delete, func, or_, select, tuple_, update
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.models.account import FOUNDER_ACCOUNT_ID, Account, Membership
from app.models.base import utcnow
from app.models.draw import DrawView
from app.models.privacy import AccountErasure
from app.models.scene import Element, Revision, Scene, SceneEvent, SceneScan, Sensor
from app.services import agent_runs, audit, blob_store, full_delete
from app.services.errors import ConflictError, GoneError
from app.services.sign_in_erasure import Eraser
from app.storage import ObjectStorage

RETENTION = timedelta(days=7)


def hold_team(db: Session, owner: UUID, *, hold: bool) -> None:
    """Keep team places and visits outside personal retention during rollback.

    Older workers select by deletion time alone, including for storage. Translate
    the dates together so cancellation preserves independently trashed visits.
    The account itself always carries the real start of the recovery window.
    """
    db.flush()
    boundary = datetime(2500, 1, 1, tzinfo=UTC)
    shift = timedelta(days=365000 if hold else -365000)
    places = select(Scene.id).where(Scene.owner_id == owner)
    for model, scope in (
        (Scene, Scene.owner_id == owner),
        (SceneScan, SceneScan.scene_id.in_(places)),
    ):
        date = model.deleted_at
        db.execute(
            update(model)
            .where(scope, date < boundary if hold else date >= boundary)
            .values(deleted_at=date + shift)
            .execution_options(synchronize_session="fetch")
        )


def delete_place(db: Session, place: Scene, now: datetime | None = None) -> None:
    now = now or utcnow()
    audit.record(db, place.owner_id, "place.deleted", place.id)
    place.deleted_at = now
    agent_runs.cancel_place(db, place.id)
    # The place takes its live visits with it. Visits deleted earlier keep
    # their own time, so restoring the place does not bring them back.
    for scan in db.scalars(
        select(SceneScan).where(SceneScan.scene_id == place.id, SceneScan.deleted_at.is_(None))
    ):
        scan.deleted_at = now


def delete_scan(db: Session, scan: SceneScan, now: datetime | None = None) -> None:
    if not scan.stopped_at:
        raise ConflictError("Stop the scan before deleting it")
    if audit.enabled(db):
        audit.record(db, db.get_one(Scene, scan.scene_id).owner_id, "scan.deleted", scan.id)
    scan.deleted_at = now or utcnow()


def restorable(deleted_at: datetime | None, now: datetime) -> None:
    if deleted_at is None:
        raise ConflictError("Not deleted")
    if now - deleted_at > RETENTION:
        raise GoneError("Deleted more than seven days ago", code="purge_due")


def restore_place(db: Session, place: Scene, now: datetime | None = None) -> None:
    now = now or utcnow()
    restorable(place.deleted_at, now)
    for scan in db.scalars(
        select(SceneScan).where(
            SceneScan.scene_id == place.id, SceneScan.deleted_at == place.deleted_at
        )
    ):
        scan.deleted_at = None
    audit.record(db, place.owner_id, "place.restored", place.id)
    place.deleted_at = None


def restore_scan(db: Session, place: Scene, scan: SceneScan, now: datetime | None = None) -> None:
    if place.deleted_at is not None:
        raise ConflictError("Restore the place first")
    restorable(scan.deleted_at, now or utcnow())
    audit.record(db, place.owner_id, "scan.restored", scan.id)
    scan.deleted_at = None


def visit_elements(db: Session, scene_id: object, sensor: object) -> list[str]:
    # Every id whose publisher is this sensor (scene_history.publisher).
    prefixes = (f"kf:{sensor}:%", f"mesh:{sensor}:%", f"tile:kf:{sensor}:%", f"real:{sensor}:%")
    return list(
        db.scalars(
            select(Revision.element_id)
            .where(
                Revision.scene_id == scene_id,
                or_(*(Revision.element_id.like(p) for p in prefixes)),
            )
            .distinct()
        )
    )


def _erase(
    db: Session,
    scan: SceneScan,
    trace: full_delete.Trace,
    *,
    write: bool,
    stores: Sequence[ObjectStorage],
) -> tuple[int, set[str]]:
    """Take a scan's elements, every version of them, out of one place that stays.
    (how many elements, keys of the files to delete with them)."""
    ids = visit_elements(db, trace.scene_id, trace.sensor_id)
    if not write:
        return len(ids), set()
    mine = Revision.element_id.in_(ids) & (Revision.scene_id == trace.scene_id)
    versions = list(db.scalars(select(Revision.version).where(mine)))
    copies = full_delete.scan_copies(db, scan, versions, stores, trace) if stores else set()
    if ids:
        # Rows now, a model's object once the caller commits.
        blob_store.delete_previews(db, trace.scene_id, versions)
        db.execute(delete(Element).where(Element.scene_id == trace.scene_id, Element.id.in_(ids)))
        db.execute(delete(Revision).where(mine))
    return len(ids), copies


def _drop_sensor(db: Session, sensor_id: UUID) -> None:
    # scan_copies deletes derived pictures when stores are supplied. A skip
    # alone never deletes a picture, and a database-only purge keeps jobs.
    sid = str(sensor_id)
    affected = select(DrawView).where(
        or_(
            DrawView.source_sensor_ids.contains([sensor_id]),
            DrawView.skipped.contains([{"sensor_id": sid}]),
            DrawView.request["hidden_sensor_id"].astext == sid,
        )
    )
    for row in db.scalars(affected.with_for_update()):
        row.skipped = [item for item in row.skipped if item["sensor_id"] != sid]
        row.source_sensor_ids = [i for i in row.source_sensor_ids if i != sensor_id]
        data = row.request.copy()
        if data.get("hidden_sensor_id") == sid:
            data["hidden_sensor_id"] = None
        if any(p["sensor_id"] == sid for p in data.get("context", {}).get("photos", [])):
            # A partial list would misrepresent the order and counts.
            del data["context"]
        row.request = data
    sensor = db.get(Sensor, sensor_id)
    if sensor is None:
        return
    # Shared timeline events have a nullable, non-cascading FK.
    # Keep the events while removing the expired sensor.
    db.execute(update(SceneEvent).where(SceneEvent.sensor_id == sensor_id).values(sensor_id=None))
    db.delete(sensor)


def purge(
    db: Session,
    now: datetime | None = None,
    *,
    write: bool = False,
    stores: Sequence[ObjectStorage] = (),
    keep_owner: UUID | None = None,
    settings: Settings | None = None,
    eraser: Eraser | None = None,
) -> dict[str, int]:
    """Remove places and visits deleted more than RETENTION ago.

    Read-only unless write. The caller commits. Places go with everything
    they own (ON DELETE CASCADE). A visit takes its own keyframes, mesh
    chunks, per-keyframe tiles, finished models, their preview bytes and its sensor. Shared
    elements (tile:place, agent, library) stay: their evidence lists name
    the visit but are not owned by it. A visit that was moved between places goes
    from each of them (full_delete.traces).

    With `stores`, a purged place also loses every file of its uploads and
    builds, and gets a DeletionReceipt (services/full_delete.py). Purging a
    place under the data rights policy requires its stores. One whose build still runs is left for the
    next pass (counted as `waiting`). `keep_owner` leaves one account's deleted places
    and visits alone, however old.
    """
    settings = settings or get_settings()
    if write and settings.rights and not stores:
        return {"places": 0, "scans": 0, "elements": 0, "accounts": 0}
    if write:
        full_delete.lock_erasures(db)
    now = now or utcnow()
    cutoff = now - RETENTION
    # A cascade must never shorten a child's own recovery window, even
    # if a legacy writer added a visit after the place was marked.
    protected = select(SceneScan.id).where(
        SceneScan.scene_id == Scene.id,
        or_(SceneScan.deleted_at.is_(None), SceneScan.deleted_at >= cutoff),
    )
    blocked = full_delete.retire_billing(db, cutoff, keep_owner) if write else set()
    from app.services import account_deletion

    pending_accounts = (
        select(Account)
        .where(
            Account.deleted_at.is_not(None),
            or_(
                Account.settings["ownerDeletion"].as_boolean().is_(True),
                select(Membership.person_id).where(Membership.account_id == Account.id).exists(),
            ),
        )
        .order_by(Account.id)
    )
    if write:
        pending_accounts = pending_accounts.with_for_update().execution_options(
            populate_existing=True
        )
    released = []
    for account in db.scalars(pending_accounts):
        if account_deletion.protected(db, account):
            blocked.add(account.id)
        elif (
            write
            and account.kind == "team"
            and account.settings.get("ownerDeletion")
            and account.deleted_at
            and account.deleted_at < cutoff
            and account.id != keep_owner
            and account.id not in blocked
        ):
            account_deletion.authorize_team_deletion(db, account.id)
            hold_team(db, account.id, hold=False)
            released.append(account.id)
    requests = select(AccountErasure.account_id).union(
        select(Account.id).where(Account.sweep_requested)
    )
    heads = select(Scene).where(Scene.deleted_at < cutoff, ~protected.exists())
    if blocked:
        heads = heads.where(Scene.owner_id.not_in(blocked))
    if not stores:
        heads = heads.where(Scene.owner_id.not_in(requests))
    if keep_owner is not None:
        heads = heads.where(Scene.owner_id != keep_owner)
    places = list(
        db.scalars(
            heads.with_for_update().execution_options(populate_existing=True) if write else heads
        )
    )
    visits = select(SceneScan).where(
        SceneScan.deleted_at < cutoff,
        SceneScan.scene_id.not_in([p.id for p in places]),
    )
    if blocked:
        visits = visits.where(
            SceneScan.scene_id.not_in(select(Scene.id).where(Scene.owner_id.in_(blocked)))
        )
    if not stores:
        visits = visits.where(
            SceneScan.scene_id.not_in(select(Scene.id).where(Scene.owner_id.in_(requests)))
        )
    if keep_owner is not None:
        kept = select(Scene.id).where(Scene.owner_id == keep_owner)
        visits = visits.where(SceneScan.scene_id.not_in(kept))
    scans = list(db.scalars(visits.with_for_update() if write else visits))
    tickets = set(db.scalars(requests)) if write else set()
    isolated = write and (settings.rights or bool(tickets))
    if not isolated:
        counts = _purge_batch(db, places, scans, now, write, stores, settings)
    else:
        counts = {"places": 0, "scans": 0, "elements": 0}
        pending: list[Scene | SceneScan] = [*places, *scans]
        for item in pending:
            key = item.id
            failure = "failedPlaces" if isinstance(item, Scene) else "failedScans"
            try:
                with db.begin_nested():
                    owner = (
                        item.owner_id
                        if isinstance(item, Scene)
                        else db.get_one(Scene, item.scene_id).owner_id
                    )
                    policy = settings
                    if owner in tickets and not settings.rights:
                        policy = settings.model_copy(
                            update={"organizations": True, "data_export": True}
                        )
                    batch = _purge_batch(
                        db,
                        [item] if isinstance(item, Scene) else [],
                        [item] if isinstance(item, SceneScan) else [],
                        now,
                        True,
                        stores,
                        policy,
                    )
                    db.flush()
                for name, n in batch.items():
                    counts[name] = counts.get(name, 0) + n
            except Exception:
                logging.getLogger("twin.retention").error(
                    "%s cleanup deferred for %s", failure, key
                )
                counts[failure] = counts.get(failure, 0) + 1
    if write:
        from app.models.account import InviteDelivery, PlaceShare

        db.execute(delete(InviteDelivery).where(InviteDelivery.sent_at <= now - timedelta(days=1)))
        # The share foreign key ends every associated opening.
        for tenant, link in db.execute(
            delete(PlaceShare)
            .where(PlaceShare.expires_at <= now)
            .returning(PlaceShare.account_id, PlaceShare.id)
        ):
            audit.record(db, tenant, "link.expired", link)
        for owner in released:
            hold_team(db, owner, hold=True)
        counts["accounts"] = full_delete.finish_accounts(
            db,
            now,
            stores=stores,
            settings=settings,
            eraser=eraser,
            failures=counts if isolated else None,
            blocked=blocked,
        )
    return counts


def _purge_batch(
    db: Session,
    places: list[Scene],
    scans: list[SceneScan],
    now: datetime,
    write: bool,
    stores: Sequence[ObjectStorage],
    settings: Settings,
) -> dict[str, int]:
    waiting = builds = 0
    if write and stores:
        at = now or utcnow()

        def ready(gone: Sequence[SceneScan], place: Scene | None = None) -> bool:
            nonlocal waiting, builds
            captures = full_delete.scan_captures(db, gone)
            if settings.rights:
                head = place or db.get_one(
                    Scene, gone[0].scene_id, with_for_update=True, populate_existing=True
                )
                scenes = {head.id}
                for visit in gone:
                    scenes.update(t.scene_id for t in full_delete.traces(db, visit))
                if full_delete.cleanup_pending(db, scenes):
                    waiting += 1
                    return False
                if place:
                    captures = full_delete.place_captures(db, place.id, gone)
                full_delete.check_sources(db, head.owner_id, captures)
            if not full_delete.quiet(db, captures, at):
                waiting += 1
                return False
            builds += len(full_delete.builds(db, captures))
            return True

        places = [p for p in places if ready(full_delete.place_scans(db, p.id), p)]
        scans = [scan for scan in scans if ready([scan])]
    counts = {"places": len(places), "scans": len(scans), "elements": 0}
    if waiting:
        counts["waiting"] = waiting
    if builds:
        counts["builds"] = builds
    for scan in scans:
        copies: set[str] = set()
        found = full_delete.traces(db, scan)
        for trace in found:
            removed, keys = _erase(db, scan, trace, write=write, stores=stores)
            counts["elements"] += removed
            copies |= keys
        if not write:
            continue
        if stores and scan.sensor_id is None:
            copies |= full_delete.scan_copies(db, scan, (), stores)
        if stores:
            owner = db.scalar(select(Scene.owner_id).where(Scene.id == scan.scene_id))
            receipt = full_delete.purge_scan_upload(
                db,
                scan,
                stores,
                owner or FOUNDER_ACCOUNT_ID,
                now,
                copies,
                multipart=settings.rights,
            )
            for name in ("objects", "objectsRemaining"):
                counts[name] = counts.get(name, 0) + receipt.counts.get(name, 0)
        if audit.enabled(db):
            audit.record(db, db.get_one(Scene, scan.scene_id).owner_id, "scan.purged", scan.id)
        full_delete.forget_moves(db, scan)
        db.delete(scan)
        db.flush()
        for trace in found:
            _drop_sensor(db, trace.sensor_id)
    if write:
        for place in places:
            audit.record(db, place.owner_id, "place.purged", place.id)
            agent_runs.cancel_place(db, place.id)
        going = {place.id for place in places}
        elsewhere: dict[UUID, set[str]] = {}
        for place in places:
            for scan in full_delete.place_scans(db, place.id):
                audit.record(db, place.owner_id, "scan.purged", scan.id)
                # Moved here from a place that stays: its old versions are still there.
                for trace in full_delete.traces(db, scan):
                    if trace.scene_id in going:
                        continue
                    removed, keys = _erase(db, scan, trace, write=True, stores=stores)
                    counts["elements"] += removed
                    elsewhere.setdefault(place.id, set()).update(keys)
                    _drop_sensor(db, trace.sensor_id)
                full_delete.forget_moves(db, scan)
        if stores:
            receipts = full_delete.purge_places(
                db, places, stores, now, elsewhere, multipart=settings.rights
            )
            for name in ("objects", "objectsRemaining"):
                swept = sum(r.counts.get(name, 0) for r in receipts)
                counts[name] = counts.get(name, 0) + swept
        if settings.rights and counts.get("objectsRemaining"):
            raise ConflictError("Storage cleanup incomplete.")
        for place in places:
            db.delete(place)
        db.flush()
    return counts


def expire_people(db: Session, hours: float, *, write: bool) -> int:
    """Expire by observation time, even for active places and disabled detectors."""
    cutoff = utcnow() - timedelta(hours=hours)
    observation = and_(
        Element.data["source"].as_string() == "live-people",
        Element.data["layer"].as_string() == "live",
        Element.data["class_name"].as_string().in_(("person", "pet")),
    )
    movement = and_(
        SceneEvent.payload["source"].as_string() == "live-people",
        SceneEvent.kind.in_(("entered", "lost")),
    )
    positions = observation & (Element.created_at < cutoff)
    events = movement & (SceneEvent.time < cutoff)
    if not write:
        return (db.scalar(select(func.count()).select_from(Element).where(positions)) or 0) + (
            db.scalar(select(func.count()).select_from(SceneEvent).where(events)) or 0
        )

    # One PostgreSQL snapshot for the three deletes. Even a backdated
    # observation committed concurrently must keep its own revision.
    removed = delete(Element).where(positions).returning(Element.scene_id, Element.version).cte()
    expired = delete(SceneEvent).where(events).returning(SceneEvent.id).cte()
    # Keep the scene head monotonic. A removed version is never reused.
    versions = (
        delete(Revision)
        .where(
            or_(
                tuple_(Revision.scene_id, Revision.version).in_(select(removed)),
                Revision.event_id.in_(select(expired)),
            )
        )
        .cte()
    )
    rows = db.scalar(
        select(
            select(func.count()).select_from(removed).scalar_subquery()
            + select(func.count()).select_from(expired).scalar_subquery()
        ).add_cte(versions)
    )
    # A fresh loss can outlive the final observation. Preserve its time and
    # label, but do not return a dangling element reference on replay.
    exists = (
        select(Element.id)
        .where(
            observation,
            Element.scene_id == SceneEvent.scene_id,
            Element.id == SceneEvent.element_refs[0].as_string(),
        )
        .exists()
    )
    db.execute(
        update(SceneEvent)
        .where(
            movement,
            SceneEvent.kind == "lost",
            func.jsonb_array_length(SceneEvent.element_refs) == 1,
            ~exists,
        )
        .values(element_refs=[])
        .execution_options(synchronize_session=False)
    )
    return int(rows or 0)
