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
from typing import NamedTuple

from botocore.exceptions import ClientError
from sqlalchemy import ColumnElement, and_, delete, func, or_, select, update
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.models import (
    Artifact,
    Asset,
    BundleSegment,
    Capture,
    CaptureFile,
    Job,
    JobStep,
    Report,
    Site,
)
from app.models.account import (
    GUEST_ACCOUNT_ID,
    AccessLog,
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
from app.models.enums import CaptureKind, CaptureStatus, RunStatus, UploadStatus
from app.models.privacy import AccountErasure, DataExport, ExpiredPrincipal, Notice
from app.models.scan_request import ScanRequest
from app.models.scene import PhotoPose, Scene, SceneEvent, ScenePreview, SceneScan
from app.models.scene_library import LibraryEntry
from app.services import audit, browser_scan, draw, jobs, live_build, sign_in_erasure
from app.services.bundle_segments import bundle_of
from app.services.db_backup import KEEP_DAILY, KEEP_WEEKLY
from app.services.errors import ConflictError
from app.services.scene_history import MOVES, without_scan
from app.storage import ObjectStorage

log = logging.getLogger(__name__)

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


def check_bundle(db: Session, owner: uuid.UUID, bundle: uuid.UUID) -> None:
    # A phone archive can predate the final capture association. Verify its scan separately.
    scene_owner = db.scalar(
        select(Scene.owner_id)
        .join(SceneScan, SceneScan.scene_id == Scene.id)
        .where(SceneScan.id == bundle)
        .with_for_update()
    )
    if scene_owner is not None and scene_owner != owner:
        raise ConflictError("Recording ownership changed.")


def check_sources(db: Session, owner: uuid.UUID, captures: Sequence[Capture]) -> None:
    """Lock both parents before their cascading deletes can remove any camera positions."""
    ids = [c.id for c in captures]
    if not ids:
        return
    locked = db.scalars(
        select(Capture.id)
        .where(Capture.id.in_(ids), Capture.owner_id == owner)
        .order_by(Capture.id)
        .with_for_update()
    )
    if set(locked) != set(ids):
        raise ConflictError("Recording ownership changed.")
    for capture in captures:
        if bundle := bundle_of(capture):
            check_bundle(db, owner, bundle)
    owned_jobs = list(
        db.scalars(select(Job.id).where(Job.capture_id.in_(ids)).order_by(Job.id).with_for_update())
    )
    conflict = (
        select(PhotoPose.job_id)
        .join(Job, Job.id == PhotoPose.job_id)
        .where(
            or_(PhotoPose.capture_id.in_(ids), PhotoPose.job_id.in_(owned_jobs)),
            Job.capture_id != PhotoPose.capture_id,
        )
        .limit(1)
    )
    if db.scalar(conflict):
        raise ConflictError("Photo position source changed.")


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
    db: Session,
    captures: Iterable[Capture],
    scan_ids: Iterable[uuid.UUID] = (),
    *,
    verify: bool = False,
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
    if verify:
        roots = tuple(prefixes)
        if any(not key.startswith(roots) for key in keys):
            raise ConflictError("Unexpected recording location.")
    return keys, prefixes


def _drop_uploads(
    db: Session,
    captures: Sequence[Capture],
    scan_ids: Collection[uuid.UUID],
    stores: Sequence[ObjectStorage],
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


def _sweep(
    store: ObjectStorage, keys: set[str], prefixes: set[str], *, multipart: bool = False
) -> tuple[int, int]:
    """Delete the keys and everything under the prefixes. (deleted, still there)."""
    if multipart and any(not store.abort_under(prefix) for prefix in prefixes):
        return 0, 1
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


def purge_places(
    db: Session,
    places: Sequence[Scene],
    stores: Sequence[ObjectStorage],
    now: datetime | None = None,
    copies: Mapping[uuid.UUID, Collection[str]] | None = None,
    *,
    multipart: bool = False,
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
        keys, prefixes = object_keys(db, captures, scan_ids, verify=multipart)
        keys.update((copies or {}).get(place.id, ()))
        prefixes.update((f"places/{place.id}/", f"scenes/{place.id}/"))
        counts: Counter[str] = Counter(uploads=len(captures))
        for store in stores:
            gone, left = _sweep(store, keys, prefixes, multipart=multipart)
            counts["objects"] += gone
            counts["objectsRemaining"] += left
        _drop_uploads(db, captures, scan_ids, stores)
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
    *,
    multipart: bool = False,
) -> DeletionReceipt:
    """A single deleted scan: its uploads and builds go too, with a receipt. `copies`: its
    files under the place's own prefixes (`scan_copies`)."""
    captures = scan_captures(db, [scan])
    now = now or utcnow()
    keys, prefixes = object_keys(db, captures, [scan.id], verify=multipart)
    keys.update(copies)
    counts: Counter[str] = Counter(uploads=len(captures))
    for store in stores:
        gone, left = _sweep(store, keys, prefixes, multipart=multipart)
        counts["objects"] += gone
        counts["objectsRemaining"] += left
    _drop_uploads(db, captures, [scan.id], stores)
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
    keys, prefixes = object_keys(db, rows)
    for store in stores:
        _sweep(store, keys, prefixes)
    for row in rows:
        db.delete(row)
    db.flush()
    return len(rows)


def purge_requests(
    db: Session,
    account: Account,
    person: Person | None,
    addresses: set[str],
    stores: Sequence[ObjectStorage],
    *,
    receipts: bool = False,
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
    return erase_requests(
        db, rows, stores[:1] if receipts else stores, account.id, receipts=receipts
    )


def erase_requests(
    db: Session,
    rows: Sequence[ScanRequest],
    stores: Sequence[ObjectStorage],
    owner: uuid.UUID = GUEST_ACCOUNT_ID,
    *,
    receipts: bool = False,
) -> dict[str, int] | None:
    if not rows:
        return {}
    counts = {"scanRequests": len(rows), "objects": 0, "objectsRemaining": 0}
    removed_by_id: Counter[uuid.UUID] = Counter()
    for row in rows:
        if not row.video_key and not receipts:
            continue
        if not stores:
            return None
        prefix = f"scan-requests/{row.id}/"
        if receipts and row.video_key and not row.video_key.startswith(prefix):
            raise ConflictError("Unexpected video location.")
        for store in stores:
            if row.video_upload_id and row.video_key:
                try:
                    store.abort_multipart(row.video_key, row.video_upload_id)
                except ClientError as exc:
                    if exc.response["Error"]["Code"] != "NoSuchUpload":
                        raise
            if receipts:
                removed, left = _sweep(store, set(), {prefix}, multipart=True)
            else:
                assert row.video_key
                removed, left = _sweep(store, {row.video_key}, {f"scan-requests/{row.id}/"})
            if left:
                return None
            counts["objects"] += removed
            removed_by_id[row.id] += removed
    for row in rows:
        audit.record(db, row.owner_id or owner, "request.purged", row.id)
        if receipts:
            receipt(db, row.owner_id or owner, "request", row.id, removed_by_id[row.id])
        db.delete(row)
    return counts


def receipt(db: Session, owner: uuid.UUID, kind: str, key: uuid.UUID, objects: int) -> None:
    now = utcnow()
    db.add(
        DeletionReceipt(
            owner_id=owner,
            subject=kind,
            subject_id=key,
            requested_at=now,
            purged_at=now,
            counts={"objects": objects, "objectsRemaining": 0},
            backups_clear_at=now + BACKUPS_KEEP,
        )
    )


def erase_reports(db: Session, emails: set[str]) -> int:
    rows = list(
        db.scalars(select(Report).where(func.lower(Report.email).in_(emails)).with_for_update())
    )
    for row in rows:
        audit.record(db, GUEST_ACCOUNT_ID, "report.purged", row.id)
        receipt(db, GUEST_ACCOUNT_ID, "report", row.id, 0)
        db.delete(row)
    return len(rows)


def expire_raw(
    db: Session, settings: Settings, stores: Sequence[ObjectStorage], now: datetime
) -> dict[str, int]:
    """Expire source recordings only. Leave the built place and its published files alone."""
    if not settings.rights or not stores:
        return {}
    result = {"recordings": 0, "requests": 0}
    if settings.request_retention_days:
        requests = list(
            db.scalars(
                select(ScanRequest)
                .where(
                    ScanRequest.created_at <= now - timedelta(days=settings.request_retention_days)
                )
                .order_by(ScanRequest.id)
                .limit(100)
                .with_for_update()
            )
        )
        if erase_requests(db, requests, stores[:1], receipts=True) is None:
            raise ConflictError("Request cleanup incomplete.")
        result["requests"] = len(requests)
    for days in (30, 90, 365):
        cutoff = now - timedelta(days=days)
        candidates = (
            select(Capture)
            .join(Account)
            .where(
                Account.deleted_at.is_(None),
                Account.settings.contains({"rawDays": days}),
                Capture.kind.in_((CaptureKind.VIDEO, CaptureKind.IMAGES)),
                Capture.status.in_(
                    (CaptureStatus.COMPLETE, CaptureStatus.ERROR, CaptureStatus.NOT_STARTED)
                ),
                Capture.created_at <= cutoff,
                Capture.files.any(),
                ~Capture.jobs.any(Job.status.in_(jobs.ACTIVE_STATUSES)),
            )
            .order_by(Capture.id)
            .limit(100)
            .with_for_update(skip_locked=True)
        )
        for capture in db.scalars(candidates):
            if any(
                f.status != UploadStatus.COMPLETE or f.created_at > cutoff for f in capture.files
            ):
                continue
            bundle = bundle_of(capture)
            prefixes = {f"captures/{capture.id}/source/"}
            if bundle:
                check_bundle(db, capture.owner_id, bundle)
                segments = list(
                    db.scalars(
                        select(BundleSegment)
                        .where(BundleSegment.bundle_id == bundle)
                        .with_for_update()
                    )
                )
                if any(
                    s.status != UploadStatus.COMPLETE or s.created_at > cutoff for s in segments
                ):
                    continue
                root = f"captures/bundles/{bundle}/"
                if any(not segment.storage_key.startswith(root) for segment in segments):
                    raise ConflictError("Unexpected segment location.")
                prefixes.add(root)
            keys = {f.storage_key for f in capture.files}
            if any(not k.startswith(f"captures/{capture.id}/") for k in keys):
                raise ConflictError("Unexpected recording location.")
            for store in stores:
                if _sweep(store, keys, prefixes, multipart=True)[1]:
                    raise ConflictError("Recording cleanup incomplete.")
            if bundle:
                db.execute(delete(BundleSegment).where(BundleSegment.bundle_id == bundle))
            capture.files.clear()
            audit.record(db, capture.owner_id, "recording.expired", capture.id)
            result["recordings"] += 1
    return result


def lock_erasures(db: Session) -> None:
    # Cancel takes the same lock, before locking the home or any place.
    db.scalars(
        select(AccountErasure.account_id).order_by(AccountErasure.account_id).with_for_update()
    ).all()


def erase_home(
    db: Session,
    account: Account,
    person: Person,
    ticket: AccountErasure,
    stores: Sequence[ObjectStorage],
    now: datetime,
    eraser: sign_in_erasure.Eraser,
) -> dict[str, int] | None:
    """What remains after place purge, including uploads with no associated visit."""
    captures = list(db.scalars(select(Capture).where(Capture.owner_id == account.id)))
    check_sources(db, account.id, captures)
    if not quiet(db, captures, now):
        return None
    sites = list(db.scalars(select(Site.id).where(Site.owner_id == account.id).with_for_update()))
    keys, prefixes = object_keys(db, captures, verify=True)
    prefixes.update(f"sites/{site}/" for site in sites)
    for asset in db.scalars(select(Asset.id).where(Asset.site_id.in_(sites))):
        prefixes.add(f"staging/assets/{asset}/")
    # The worker holds this claim while writing. Take it before listing its last parts.
    db.scalar(select(DataExport.id).where(DataExport.person_id == person.id).with_for_update())
    prefixes.add(f"exports/{person.id}/")
    if person.photo_key:
        if not person.photo_key.startswith(f"people/{person.id}/"):
            raise ConflictError("Unexpected profile location.")
        keys.add(person.photo_key)
    prefixes.add(f"people/{person.id}/")
    counts = Counter(
        places=0, uploads=len(captures), sites=len(sites), objects=0, objectsRemaining=0
    )
    for row in db.scalars(
        select(DeletionReceipt).where(
            DeletionReceipt.owner_id == account.id,
            DeletionReceipt.subject.in_(("place", "scan")),
            DeletionReceipt.purged_at >= ticket.requested_at,
        )
    ):
        counts["places"] += int(row.subject == "place")
        for key in ("uploads", "objects", "objectsRemaining"):
            counts[key] += row.counts.get(key, 0)
    for store in stores:
        gone, left = _sweep(store, keys, prefixes, multipart=True)
        counts["objects"] += gone
        counts["objectsRemaining"] += left
    if counts["objectsRemaining"]:
        raise ConflictError("Storage cleanup incomplete.")
    _drop_uploads(db, captures, (), stores)
    for capture in captures:
        db.delete(capture)
    db.flush()
    db.execute(delete(Site).where(Site.owner_id == account.id))
    db.execute(delete(AccessLog).where(AccessLog.owner_id == account.id))
    counts["signInRows"] = eraser.erase(db, ticket.subject)
    db.add(ExpiredPrincipal(principal_id=person.principal_id, until_at=now + timedelta(minutes=16)))
    if ticket.email:
        db.add(Notice(email=ticket.email, event="done"))
    return dict(counts)


def finish_accounts(
    db: Session,
    now: datetime | None = None,
    *,
    stores: Sequence[ObjectStorage] = (),
    settings: Settings | None = None,
    eraser: sign_in_erasure.Eraser | None = None,
) -> int:
    """Accounts deleted by their owner whose places are all purged: forget who they were
    and write the account's receipt. The row stays as a tombstone for the receipts."""
    now = now or utcnow()
    done = 0
    from app.services import place_retention

    settings = settings or get_settings()
    lock_erasures(db)
    if settings.rights:
        db.execute(delete(ExpiredPrincipal).where(ExpiredPrincipal.until_at <= now))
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
        ticket = db.get(AccountErasure, account.id)
        if ticket and (
            not settings.rights
            or not stores
            or now < ticket.requested_at + place_retention.RETENTION
        ):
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
        if ticket:
            if (
                not person
                or ticket.person_id != person.id
                or person.deleted_at != ticket.requested_at
                or account.deleted_at != ticket.requested_at
            ):
                raise ConflictError("Deletion state changed.")
            addresses = {ticket.email} if ticket.email else set()
        counts = purge_requests(db, account, person, addresses, stores, receipts=bool(ticket))
        if counts is None:
            continue
        if ticket and person:
            extra = erase_home(
                db,
                account,
                person,
                ticket,
                stores,
                now,
                eraser or sign_in_erasure.configured(settings),
            )
            if extra is None:
                continue
            counts["reports"] = erase_reports(db, addresses)
            for kind, total in extra.items():
                counts[kind] = counts.get(kind, 0) + total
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
            erase_identity(db, person, addresses)
            audit.record(db, account.id, "account.purged", account.id)
        if ticket:
            db.delete(account)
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
