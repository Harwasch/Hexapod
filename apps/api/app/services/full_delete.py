"""Delete a place everywhere, and prove it.

place_retention.purge removes a place's rows once its restore window has passed. This
is the part that reaches the files: the raw uploads of its scans, their bundle segments,
every build's outputs, published tiles and anything under places/<scene_id>/ and
scenes/<scene_id>/, in the private bucket and the public one. Each object is deleted, then
every prefix is listed again, and a DeletionReceipt records what went and what (must be
nothing) remained.

A build writes files until it stops, so nothing is swept while one runs (`quiet`): it is
cancelled, and the next pass deletes. What builds left on the worker's own volume goes when
the worker finds no job for it (app/worker/disk.py `forget`).

The receipt also says when the last database backup holding the rows ages out, since a
backup can't be edited: BACKUPS_KEEP after the purge.
"""

from __future__ import annotations

import logging
import re
import uuid
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any, NamedTuple

from botocore.exceptions import ClientError
from sqlalchemy import ColumnElement, and_, delete, func, or_, select, text, update
from sqlalchemy.orm import Session

from app.models import Artifact, BundleSegment, Capture, CaptureFile, Job, JobStep
from app.models.account import (
    Account,
    DeletionReceipt,
    InviteDelivery,
    Membership,
    OrganizationInvite,
    Person,
    PlaceKey,
    PlaceShare,
    SupportGrant,
)
from app.models.agent_run import AgentRun
from app.models.base import utcnow
from app.models.draw import DrawView
from app.models.enums import RunStatus
from app.models.scan_request import ScanRequest
from app.models.scene import Scene, SceneEvent, ScenePreview, SceneScan
from app.models.scene_library import LibraryEntry
from app.services import audit, browser_scan, draw, jobs, live_build
from app.services.bundle_segments import bundle_of
from app.services.db_backup import KEEP_DAILY, KEEP_WEEKLY
from app.services.scene_history import MOVES, without_scan
from app.storage import ObjectStorage

log = logging.getLogger("twin.retention")

#: How old the oldest backup copy gets (db_backup.to_prune): the daily copies, then the
#: newest of each earlier week. Longer than Neon's own restore window. A day to spare.
BACKUPS_KEEP = timedelta(days=KEEP_DAILY + 7 * (KEEP_WEEKLY - 1) + 1)
#: How long after a stopped build let go its last write may still land.
SETTLE = timedelta(hours=1)
#: No remote call runs this long, so one still written down is over (worker/reaper.py).
CALL_OVER = timedelta(days=1)


def place_scans(db: Session, scene_id: uuid.UUID) -> list[SceneScan]:
    return list(db.scalars(select(SceneScan).where(SceneScan.scene_id == scene_id)))


def scan_captures(db: Session, scans: Sequence[SceneScan]) -> list[Capture]:
    """Uploads of these scans and of no other: the archive, linked or only begun, and the
    one the builds during the scan ran on."""
    ids = [scan.id for scan in scans]
    if not ids:
        return []
    linked = [scan.capture_id for scan in scans if scan.capture_id is not None]
    elsewhere = select(SceneScan.capture_id).where(
        SceneScan.id.not_in(ids), SceneScan.capture_id.is_not(None)
    )
    slugs = [f"{kind}-{scan_id}" for scan_id in ids for kind in ("hex", "live")]
    return list(
        db.scalars(
            select(Capture).where(
                or_(Capture.id.in_(linked), Capture.slug.in_(slugs)),
                Capture.id.not_in(elsewhere),
            )
        )
    )


def place_captures(db: Session, scene_id: uuid.UUID, scans: Sequence[SceneScan]) -> list[Capture]:
    """`scan_captures`, and browser recordings that never became a scan: begun, not finished."""
    found = scan_captures(db, scans)
    known = {capture.id for capture in found}
    return found + [
        row for row in db.scalars(browser_scan.recordings_of(scene_id)) if row.id not in known
    ]


def builds(db: Session, captures: Sequence[Capture]) -> list[Job]:
    return list(db.scalars(select(Job).where(Job.capture_id.in_([c.id for c in captures]))))


def quiet(db: Session, captures: Sequence[Capture], now: datetime) -> bool:
    """Whether every build of these uploads has stopped writing; cancels those that have
    not. The uploads stay locked, so no build of them starts before the caller commits."""
    from app.worker.steps import REMOTE_CALLS

    db.scalars(
        select(Capture.id).where(Capture.id.in_([c.id for c in captures])).with_for_update()
    ).all()
    still = False
    for job in builds(db, captures):
        db.refresh(job, with_for_update=True)
        if job.status in jobs.ACTIVE_STATUSES:
            jobs.mark_cancelled(job, now)
        if job.claimed_at is None:
            continue  # no worker ever had it
        lease, ended = job.lease_expires_at, job.finished_at or job.updated_at
        held = lease is not None and lease > now - SETTLE
        just_stopped = job.status is RunStatus.CANCELLED and ended > now - SETTLE
        called = ended > now - CALL_OVER and any(
            (step.metrics or {}).get(REMOTE_CALLS) for step in job.steps
        )
        still |= held or just_stopped or called
    db.flush()
    return not still


def object_keys(
    db: Session, captures: Iterable[Capture], scan_ids: Iterable[uuid.UUID] = ()
) -> tuple[set[str], set[str]]:
    """(exact keys, prefixes) holding these uploads and their builds, and what these scans
    sent while they were recorded, whether or not an archive followed."""
    keys: set[str] = set()
    prefixes: set[str] = set()
    for scan_id in scan_ids:  # a scan's bundle has the scan's id
        prefixes.add(f"captures/bundles/{scan_id}/")
        keys.update(
            db.scalars(select(BundleSegment.storage_key).where(BundleSegment.bundle_id == scan_id))
        )
    for capture in captures:
        prefixes.add(f"captures/{capture.id}/")
        keys.update(
            db.scalars(select(CaptureFile.storage_key).where(CaptureFile.capture_id == capture.id))
        )
        bundle = bundle_of(capture)
        if bundle is not None:
            prefixes.add(f"captures/bundles/{bundle}/")
            keys.update(
                db.scalars(
                    select(BundleSegment.storage_key).where(BundleSegment.bundle_id == bundle)
                )
            )
        for job_id in db.scalars(select(Job.id).where(Job.capture_id == capture.id)):
            prefixes.add(f"runs/{job_id}/")
            keys.update(
                db.scalars(
                    select(Artifact.storage_key)
                    .join(JobStep, JobStep.id == Artifact.job_step_id)
                    .where(JobStep.job_id == job_id)
                )
            )
    return keys, prefixes


def _drop_uploads(
    db: Session,
    captures: Sequence[Capture],
    scan_ids: Collection[uuid.UUID],
    stores: Sequence[ObjectStorage],
    pending: dict[str, Any] | None = None,
) -> None:
    """End unfinished uploads, whose parts no listing shows, and delete the live segments'
    rows, which hang on no upload row."""
    bundles = {*scan_ids, *(b for c in captures if (b := bundle_of(c)) is not None)}
    unfinished = [
        *db.execute(
            select(CaptureFile.storage_key, CaptureFile.upload_id).where(
                CaptureFile.capture_id.in_([c.id for c in captures]),
                CaptureFile.upload_id.is_not(None),
            )
        ).tuples(),
        *db.execute(
            select(BundleSegment.storage_key, BundleSegment.upload_id).where(
                BundleSegment.bundle_id.in_(bundles), BundleSegment.upload_id.is_not(None)
            )
        ).tuples(),
    ]
    for key, upload in unfinished:
        assert upload is not None
        if pending is not None:
            pending["uploads"].append([key, upload])
            continue
        for store in stores:
            try:
                store.abort_multipart(key, upload)
            except ClientError as error:
                if error.response["Error"]["Code"] != "NoSuchUpload":
                    log.warning("could not end an unfinished upload: %s", type(error).__name__)
    db.execute(delete(BundleSegment).where(BundleSegment.bundle_id.in_(bundles)))


class Trace(NamedTuple):
    """A place that holds a scan's evidence, and the sensor its elements are named after."""

    scene_id: uuid.UUID
    sensor_id: uuid.UUID


def _moves(scan: SceneScan) -> ColumnElement[bool]:
    """The events that say this scan left a place or came to one."""
    return and_(
        SceneEvent.kind.in_(MOVES),
        SceneEvent.payload["scan"]["id"].astext == str(scan.id),
    )


def traces(db: Session, scan: SceneScan) -> list[Trace]:
    """Where a scan is, then everywhere it was moved from. A move gives it a new sensor and
    leaves its old versions in the first place's history (api/v1/places.py `transfer`)."""
    found = [Trace(scan.scene_id, scan.sensor_id)] if scan.sensor_id else []
    departed = select(SceneEvent.scene_id, SceneEvent.payload["scan"]["sensorId"].astext).where(
        _moves(scan), SceneEvent.kind == "departed"
    )
    for place, sensor in db.execute(departed.order_by(SceneEvent.time)).tuples():
        if sensor and (trace := Trace(place, uuid.UUID(sensor))) not in found:
            found.append(trace)
    return found


def forget_moves(db: Session, scan: SceneScan) -> None:
    """The places' timelines keep that something came and went, not which scan it was."""
    for event in db.scalars(select(SceneEvent).where(_moves(scan))):
        event.payload = without_scan(event.payload)


def scan_copies(
    db: Session,
    scan: SceneScan,
    versions: Collection[int],
    stores: Sequence[ObjectStorage],
    at: Trace | None = None,
) -> set[str]:
    """Keys holding a scan's photos and models in a place that stays: its previews, and what
    was copied out for the modeling agent. Judge runs lose their pairs of this scan. `at`:
    a place it was moved from, instead of the one it is in."""
    place, sensor = at or (scan.scene_id, scan.sensor_id)
    keys = {
        key
        for key in db.scalars(
            select(ScenePreview.object_key).where(
                ScenePreview.scene_id == place, ScenePreview.version.in_(versions)
            )
        )
        if key
    }
    # Its old place can still hold pictures drawn from it under its previous sensor.
    history = traces(db, scan)
    sensors = {trace.sensor_id for trace in history}
    if sensors:
        if audit.enabled(db):
            affected = select(DrawView).where(
                or_(
                    *(
                        and_(
                            DrawView.scene_id == trace.scene_id,
                            or_(
                                DrawView.source_sensor_ids.overlap([trace.sensor_id]),
                                DrawView.request["hidden_sensor_id"].astext == str(trace.sensor_id),
                                DrawView.skipped.contains([{"sensor_id": str(trace.sensor_id)}]),
                            ),
                        )
                        for trace in history
                    )
                )
            )
        else:
            affected = select(DrawView).where(DrawView.source_sensor_ids.overlap(sorted(sensors)))
        for row in db.scalars(affected.with_for_update()):
            keys.update(draw.key(row, kind) for kind in ("picture", "real-photo"))
            db.delete(row)
    wanted = {str(version) for version in versions}
    root = re.escape(f"scenes/{place}/mcp/")
    for store in stores:
        for key in _list(store, f"scenes/{place}/mcp/"):
            copy = re.match(root + r"(?:frames|mesh)/([0-9]+)[./]", key)
            if copy and copy[1] in wanted:
                keys.add(key)
    for entry in db.scalars(
        select(LibraryEntry).where(
            LibraryEntry.scene_id == place,
            LibraryEntry.kind == "agent",
            LibraryEntry.key.startswith("judge/"),
        )
    ):
        pairs = entry.data.get("renders", [])
        ours = [row for row in pairs if row["ref"].startswith(f"kf:{sensor}:")]
        if ours:
            keys.update(row[side] for row in ours for side in ("photo", "render"))
            # An error map is drawn over all of a run's photos.
            keys.update(entry.data.get("overlays", []))
            kept = [row for row in pairs if row not in ours]
            entry.data = {**entry.data, "renders": kept, "overlays": []}
    if scan.deleted_at is not None:
        # An agent's saved workspace holds the photos it could see.
        keys.update(
            key
            for key in db.scalars(
                select(AgentRun.save_key).where(
                    AgentRun.scene_id == place, AgentRun.created_at < scan.deleted_at
                )
            )
            if key
        )
    return keys


def _sweep(store: ObjectStorage, keys: set[str], prefixes: set[str]) -> tuple[int, int]:
    """Delete the keys and everything under the prefixes. (deleted, still there)."""
    found = {key for key in keys if store.head_object(key) is not None}
    for prefix in prefixes:
        found.update(_list(store, prefix))
    for key in sorted(found):
        store.delete_object(key)
    remaining = sum(1 for prefix in prefixes for _ in _list(store, prefix))
    remaining += sum(1 for key in keys if store.head_object(key) is not None)
    return len(found), remaining


def _list(store: ObjectStorage, prefix: str) -> Iterable[str]:
    token: str | None = None
    while True:
        page = store.list_objects(prefix, continuation_token=token)
        yield from (item.key for item in page.objects)
        token = page.next_continuation_token
        if not token:
            return


def _work(db: Session, keys: set[str], prefixes: set[str]) -> dict[str, Any] | None:
    """Store private cleanup work separately from the public receipt counts."""
    from app.config import get_settings

    settings = db.info.get("billing") or get_settings()
    if settings.billing == "off" and not db.info.get("billing_cleanup"):
        return None
    return dict(keys=sorted(keys), prefixes=sorted(prefixes), uploads=[])


def drain_storage(db: Session, stores: Sequence[ObjectStorage]) -> None:
    """Use a fresh transaction for each committed receipt. Retry even after a restart."""
    if not stores:
        return
    ids = list(
        db.scalars(select(DeletionReceipt.id).where(DeletionReceipt.pending_storage.is_not(None)))
    )
    for key in ids:
        receipt = db.get(DeletionReceipt, key, with_for_update=True, populate_existing=True)
        if not receipt or not (work := receipt.pending_storage):
            db.rollback()
            continue
        removed = left = 0
        for store in stores:
            try:
                for name, upload in work["uploads"]:
                    try:
                        store.abort_multipart(name, upload)
                    except ClientError as error:
                        if error.response["Error"]["Code"] != "NoSuchUpload":
                            raise
                gone, remaining = _sweep(store, set(work["keys"]), set(work["prefixes"]))
                removed += gone
                left += remaining
            except Exception:
                left += 1
        receipt.counts = dict(
            receipt.counts,
            objects=receipt.counts.get("objects", 0) + removed,
            objectsRemaining=left,
        )
        if left:
            log.error("Storage erasure pending for receipt %s", key)
        else:
            receipt.pending_storage = None
        db.commit()


def retire_billing(
    db: Session, cutoff: datetime, keep_owner: uuid.UUID | None = None
) -> set[uuid.UUID]:
    """Resolve provider work before locking places. Keep failed owners intact."""
    from app.services import billing, entitlements

    blocked = set()
    query = (
        select(Account.id)
        .where(Account.deleted_at <= cutoff, Account.billing_state != {})
        .order_by(Account.id)
    )
    if keep_owner:
        query = query.where(Account.id != keep_owner)
    for key in list(db.scalars(query)):
        try:
            # A slow provider must never inherit a lock on a previous tenant.
            with Session(
                db.get_bind(),
                info={k: db.info[k] for k in ("billing", "billing_client") if k in db.info},
            ) as tenant:
                entitlements.serialize(tenant, key)
                account = tenant.get(Account, key)
                if account and account.deleted_at and account.deleted_at <= cutoff:
                    entitlements.erase(tenant, account)
                    tenant.commit()
        except billing.PROVIDER_ERRORS:
            blocked.add(key)
            log.error("Billing erasure pending for organization %s", key)
    # During rollback a provider-bound account can still be pending. Keep the
    # rest of this pass on the same commit-before-removal path.
    db.info["billing_cleanup"] = bool(blocked)
    return blocked


def purge_places(
    db: Session,
    places: Sequence[Scene],
    stores: Sequence[ObjectStorage],
    now: datetime | None = None,
    copies: Mapping[uuid.UUID, Collection[str]] | None = None,
) -> list[DeletionReceipt]:
    """Delete every file of these places and their uploads, delete the upload rows, and
    write one receipt per place. `copies`: by place, the files its scans left under places
    they were moved from. The caller deletes the place rows and commits."""
    now = now or utcnow()
    receipts = []
    for place in places:
        scans = place_scans(db, place.id)
        scan_ids = [scan.id for scan in scans]
        captures = place_captures(db, place.id, scans)
        keys, prefixes = object_keys(db, captures, scan_ids)
        keys.update((copies or {}).get(place.id, ()))
        prefixes.update((f"places/{place.id}/", f"scenes/{place.id}/"))
        counts: Counter[str] = Counter(uploads=len(captures))
        pending = _work(db, keys, prefixes)
        if pending is not None:
            counts["objectsRemaining"] = 1
        else:
            for store in stores:
                gone, left = _sweep(store, keys, prefixes)
                counts["objects"] += gone
                counts["objectsRemaining"] += left
        _drop_uploads(db, captures, scan_ids, stores, pending)
        for capture in captures:
            # Job and file rows go with it (ON DELETE CASCADE).
            db.execute(
                update(SceneScan).where(SceneScan.capture_id == capture.id).values(capture_id=None)
            )
            db.delete(capture)
        db.execute(delete(PlaceKey).where(PlaceKey.scene_id == place.id))
        db.execute(delete(SupportGrant).where(SupportGrant.scene_id == place.id))
        receipt = DeletionReceipt(
            owner_id=place.owner_id,
            subject="place",
            subject_id=place.id,
            requested_at=place.deleted_at or now,
            purged_at=now,
            counts=dict(counts),
            pending_storage=pending,
            backups_clear_at=now + BACKUPS_KEEP,
        )
        db.add(receipt)
        receipts.append(receipt)
    db.flush()
    return receipts


def purge_scan_upload(
    db: Session,
    scan: SceneScan,
    stores: Sequence[ObjectStorage],
    owner_id: uuid.UUID,
    now: datetime | None = None,
    copies: Iterable[str] = (),
) -> DeletionReceipt:
    """A single deleted scan: its uploads and builds go too, with a receipt. `copies`: its
    files under the place's own prefixes (`scan_copies`)."""
    captures = scan_captures(db, [scan])
    now = now or utcnow()
    keys, prefixes = object_keys(db, captures, [scan.id])
    keys.update(copies)
    counts: Counter[str] = Counter(uploads=len(captures))
    pending = _work(db, keys, prefixes)
    if pending is not None:
        counts["objectsRemaining"] = 1
    else:
        for store in stores:
            gone, left = _sweep(store, keys, prefixes)
            counts["objects"] += gone
            counts["objectsRemaining"] += left
    _drop_uploads(db, captures, [scan.id], stores, pending)
    if scan.capture_id is not None:
        scan.capture_id = None
        db.flush()
    for row in captures:
        db.delete(row)
    receipt = DeletionReceipt(
        owner_id=owner_id,
        subject="scan",
        subject_id=scan.id,
        requested_at=scan.deleted_at or now,
        purged_at=now,
        counts=dict(counts),
        pending_storage=pending,
        backups_clear_at=now + BACKUPS_KEEP,
    )
    db.add(receipt)
    return receipt


#: The files of a round (its copy of the photos, its model) are of no use once the build of
#: the whole scan is there. The model shown in the place is stored with the place.
KEEP_ROUNDS = timedelta(days=2)


def purge_rounds(db: Session, stores: Sequence[ObjectStorage], now: datetime | None = None) -> int:
    """Delete what the builds during a scan left behind. The scan's own upload is not here."""
    now = now or utcnow()
    old = now - KEEP_ROUNDS
    found = list(
        db.scalars(
            select(Capture)
            .where(Capture.metadata_.has_key(live_build.SCAN), Capture.updated_at < old)
            .limit(50)
        )
    )
    rows = [row for row in found if quiet(db, [row], now)]
    defer = bool(rows and stores and _work(db, set(), set()) is not None)
    if not defer:
        keys, prefixes = object_keys(db, rows)
        for store in stores:
            _sweep(store, keys, prefixes)
    for row in rows:
        if defer:
            keys, prefixes = object_keys(db, [row])
            db.add(
                DeletionReceipt(
                    owner_id=row.owner_id,
                    subject="round",
                    subject_id=row.id,
                    requested_at=now,
                    purged_at=now,
                    counts={"objectsRemaining": 1},
                    pending_storage=_work(db, keys, prefixes),
                    backups_clear_at=now + BACKUPS_KEEP,
                )
            )
        db.delete(row)
    db.flush()
    return len(rows)


def purge_requests(
    db: Session,
    account: Account,
    person: Person | None,
    addresses: set[str],
    stores: Sequence[ObjectStorage],
    pending: dict[str, Any] | None = None,
) -> dict[str, int] | None:
    """Keep the rows for a retry until the private upload is gone, including its parts."""
    owned = ScanRequest.owner_id == account.id
    if person:
        owned = owned | (ScanRequest.requested_by == person.id)
    if addresses:
        # Visitor forms were never an authenticated assertion of organization membership.
        owned = owned | (
            ScanRequest.owner_id.is_(None) & func.lower(ScanRequest.email).in_(addresses)
        )
    rows = list(
        db.scalars(
            select(ScanRequest)
            .where(owned)
            .order_by(ScanRequest.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    if not rows:
        return {}
    counts = {"scanRequests": len(rows), "objects": 0, "objectsRemaining": 0}
    for row in rows:
        if not row.video_key:
            continue
        if not stores:
            return None
        if pending is not None:
            pending["keys"].append(row.video_key)
            pending["prefixes"].append(f"scan-requests/{row.id}/")
            if row.video_upload_id:
                pending["uploads"].append([row.video_key, row.video_upload_id])
            counts["objectsRemaining"] = 1
            continue
        for store in stores:
            if row.video_upload_id:
                try:
                    store.abort_multipart(row.video_key, row.video_upload_id)
                except ClientError as exc:
                    if exc.response["Error"]["Code"] != "NoSuchUpload":
                        raise
            removed, left = _sweep(store, {row.video_key}, {f"scan-requests/{row.id}/"})
            if left:
                return None
            counts["objects"] += removed
    for row in rows:
        audit.record(db, row.owner_id or account.id, "request.purged", row.id)
        db.delete(row)
    return counts


def finish_accounts(
    db: Session,
    now: datetime | None = None,
    *,
    stores: Sequence[ObjectStorage] = (),
    blocked: set[uuid.UUID] | None = None,
) -> int:
    """Accounts deleted by their owner whose places are all purged: forget who they were
    and write the account's receipt. The row stays as a tombstone for the receipts."""
    now = now or utcnow()
    done = 0
    from app.config import get_settings
    from app.services import place_retention, signin

    if blocked is None:
        blocked = retire_billing(db, now - place_retention.RETENTION)
    switched_on = get_settings().auth_self_hosted
    if audit.enabled(db):
        from app.services.account_deletion import schedule_empty_teams

        schedule_empty_teams(db, now)
    personal: ColumnElement[bool] = Account.principal_id.is_not(None)
    if audit.enabled(db):
        personal &= (Account.deleted_at <= now - place_retention.RETENTION) | ~select(
            Person.id
        ).where(Person.principal_id == Account.principal_id).exists()
    pending = (
        select(Account)
        .where(
            Account.deleted_at.is_not(None),
            or_(
                personal,
                (Account.kind == "team")
                & (Account.deleted_at <= now - place_retention.RETENTION)
                & ~select(DeletionReceipt.id)
                .where(DeletionReceipt.owner_id == Account.id, DeletionReceipt.subject == "account")
                .exists(),
            ),
        )
        .order_by(Account.id)
        .with_for_update()
    )
    for account in db.scalars(pending.execution_options(populate_existing=True)):
        if account.id in blocked or account.billing_state:
            continue
        # Someone who moved to the sign-in service keeps rows there after going back.
        hosted = switched_on or signin.kept(db, account.principal_id)
        if hosted and account.deleted_at and account.deleted_at > now - place_retention.RETENTION:
            continue
        if db.scalar(select(Scene.id).where(Scene.owner_id == account.id).limit(1)):
            continue
        person = None
        addresses: set[str] = set()
        if account.kind != "team":
            person = db.scalar(
                select(Person).where(Person.principal_id == account.principal_id).with_for_update()
            )
            addresses = {
                email.lower()
                for email in (account.email, person.email if person else None)
                if email
            }
        work = _work(db, set(), set())
        counts = purge_requests(db, account, person, addresses, stores, work)
        if counts is None:
            continue
        if account.kind == "team":
            for member in db.scalars(
                delete(Membership)
                .where(Membership.account_id == account.id)
                .returning(Membership.person_id)
            ):
                audit.record(db, account.id, "membership.removed", member)
            for invite in db.scalars(
                delete(OrganizationInvite)
                .where(OrganizationInvite.account_id == account.id)
                .returning(OrganizationInvite.id)
            ):
                audit.record(db, account.id, "invite.revoked", invite)
            db.execute(delete(InviteDelivery).where(InviteDelivery.account_id == account.id))
            audit.record(db, account.id, "organization.purged", account.id)
        else:
            if person:
                audit.record(db, account.id, "person.purged", person.id)
            if hosted and person:
                person.deleted_at = person.deleted_at or account.deleted_at
                db.flush()
                db.execute(text("SELECT auth.erase_user(:person)"), {"person": person.id})
            erase_identity(db, person, addresses)
            audit.record(db, account.id, "account.purged", account.id)
        account.settings = {}
        account.name = "Deleted"
        account.suspension_reason = None
        account.principal_id = None
        account.email = None
        db.add(
            DeletionReceipt(
                owner_id=account.id,
                subject="account",
                subject_id=account.id,
                requested_at=account.deleted_at,
                purged_at=now,
                counts=counts,
                pending_storage=work if work and work["keys"] else None,
                backups_clear_at=now + BACKUPS_KEEP,
            )
        )
        done += 1
    db.flush()
    return done


def erase_identity(db: Session, person: Person | None, addresses: set[str]) -> None:
    """Shared by the purge and the legacy writer reconciliation."""
    from app.services import place_keys

    for model, action in (
        (OrganizationInvite, "invite.revoked"),
        (PlaceShare, "share.revoked"),
    ):
        for tenant, key in db.execute(
            delete(model)
            .where(func.lower(model.email).in_(addresses))
            .returning(model.account_id, model.id)
        ):
            audit.record(db, tenant, action, key)
    db.execute(
        delete(InviteDelivery).where(
            InviteDelivery.address_hash.in_([place_keys.digest(email) for email in addresses])
        )
    )
    if person:
        from app.services.account_deletion import remove_involuntary

        for tenant in db.scalars(
            select(Membership.account_id)
            .where(Membership.person_id == person.id)
            .order_by(Membership.account_id)
        ):
            remove_involuntary(db, tenant, person.id)
        db.flush()
        db.delete(person)
