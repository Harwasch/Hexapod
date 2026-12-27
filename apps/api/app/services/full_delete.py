"""Delete a place everywhere, and prove it.

place_retention.purge removes a place's rows once its restore window has passed. This
is the part that reaches the files: the raw uploads of its scans, their bundle segments,
every build's outputs, published tiles and anything under places/<scene_id>/, in the
private bucket and the public one. Each object is deleted, then every prefix is listed
again, and a DeletionReceipt records what went and what (must be nothing) remained.

The receipt also says when the last database backup holding the rows ages out, since a
backup can't be edited: BACKUPS_KEEP after the purge.
"""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Iterable, Sequence
from datetime import datetime, timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.models import Artifact, BundleSegment, Capture, CaptureFile, Job, JobStep
from app.models.account import Account, DeletionReceipt, PlaceKey, SupportGrant
from app.models.base import utcnow
from app.models.scene import Scene, SceneScan
from app.services import live_build
from app.services.bundle_segments import bundle_of
from app.services.db_backup import KEEP_DAILY, KEEP_WEEKLY
from app.storage import ObjectStorage

#: How old the oldest backup copy gets (db_backup.to_prune): the daily copies, then the
#: newest of each earlier week. Longer than Neon's own restore window. A day to spare.
BACKUPS_KEEP = timedelta(days=KEEP_DAILY + 7 * (KEEP_WEEKLY - 1) + 1)


def place_captures(db: Session, scene_ids: Sequence[uuid.UUID]) -> list[Capture]:
    """Uploads that belong to these places' scans and to no scan of another place."""
    if not scene_ids:
        return []
    linked = select(SceneScan.capture_id).where(
        SceneScan.scene_id.in_(scene_ids), SceneScan.capture_id.is_not(None)
    )
    elsewhere = select(SceneScan.capture_id).where(
        SceneScan.scene_id.not_in(scene_ids), SceneScan.capture_id.is_not(None)
    )
    found = list(
        db.scalars(select(Capture).where(Capture.id.in_(linked), Capture.id.not_in(elsewhere)))
    )
    for scan_id in db.scalars(select(SceneScan.id).where(SceneScan.scene_id.in_(scene_ids))):
        if (rounds := live_build.capture_of(db, scan_id)) is not None:
            found.append(rounds)
    return found


def object_keys(db: Session, captures: Iterable[Capture]) -> tuple[set[str], set[str]]:
    """(exact keys, prefixes) holding these uploads and their builds."""
    keys: set[str] = set()
    prefixes: set[str] = set()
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


def purge_places(
    db: Session,
    places: Sequence[Scene],
    stores: Sequence[ObjectStorage],
    now: datetime | None = None,
) -> list[DeletionReceipt]:
    """Delete every file of these places and their uploads, delete the upload rows, and
    write one receipt per place. The caller deletes the place rows and commits."""
    now = now or utcnow()
    receipts = []
    for place in places:
        captures = place_captures(db, [place.id])
        keys, prefixes = object_keys(db, captures)
        prefixes.add(f"places/{place.id}/")
        counts: Counter[str] = Counter(uploads=len(captures))
        for store in stores:
            gone, left = _sweep(store, keys, prefixes)
            counts["objects"] += gone
            counts["objectsRemaining"] += left
        for capture in captures:
            # Jobs, files, segments rows go with it (ON DELETE CASCADE).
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
) -> DeletionReceipt | None:
    """A single deleted scan: its raw upload and builds go too, with a receipt."""
    capture = db.get(Capture, scan.capture_id) if scan.capture_id else None
    if capture is not None and db.scalar(
        select(SceneScan.id).where(SceneScan.capture_id == capture.id, SceneScan.id != scan.id)
    ):
        capture = None
    captures = [c for c in (capture, live_build.capture_of(db, scan.id)) if c is not None]
    if not captures:
        return None
    now = now or utcnow()
    keys, prefixes = object_keys(db, captures)
    counts: Counter[str] = Counter(uploads=len(captures))
    for store in stores:
        gone, left = _sweep(store, keys, prefixes)
        counts["objects"] += gone
        counts["objectsRemaining"] += left
    if capture is not None:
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
    old = (now or utcnow()) - KEEP_ROUNDS
    rows = list(
        db.scalars(
            select(Capture)
            .where(Capture.metadata_.has_key(live_build.SCAN), Capture.updated_at < old)
            .limit(50)
        )
    )
    keys, prefixes = object_keys(db, rows)
    for store in stores:
        _sweep(store, keys, prefixes)
    for row in rows:
        db.delete(row)
    db.flush()
    return len(rows)


def finish_accounts(db: Session, now: datetime | None = None) -> int:
    """Accounts deleted by their owner whose places are all purged: forget who they were
    and write the account's receipt. The row stays as a tombstone for the receipts."""
    now = now or utcnow()
    done = 0
    pending = select(Account).where(
        Account.deleted_at.is_not(None), Account.principal_id.is_not(None)
    )
    for account in db.scalars(pending):
        if db.scalar(select(Scene.id).where(Scene.owner_id == account.id).limit(1)):
            continue
        account.principal_id = None
        account.email = None
        db.add(
            DeletionReceipt(
                owner_id=account.id,
                subject="account",
                subject_id=account.id,
                requested_at=account.deleted_at,
                purged_at=now,
                counts={},
                backups_clear_at=now + BACKUPS_KEEP,
            )
        )
        done += 1
    db.flush()
    return done
