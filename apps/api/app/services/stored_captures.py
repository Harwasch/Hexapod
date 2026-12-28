"""Which of a phone's uploaded scans the server can stand in for.

The phone deletes its only copy of the raw recording on this answer, so a scan is
confirmed only while every byte it was made of is in storage right now: its archive,
and each live segment the archive left out because the server vouched for it. A build must
also have opened it: only that joins the movie sent in pieces and checks every hash, and
when it fails the server asks the phone for the whole recording again. The
upload's own "complete" is not enough (`bundle_segments.require_full_archive`).
"""

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import BundleSegment, Capture, CaptureFile, Job, JobStep
from app.models.enums import RunStatus, UploadStatus
from app.schemas import scene as s
from app.services import bundle_segments, phone_history
from app.storage import ObjectStorage


def confirmed(
    db: Session,
    storage: ObjectStorage,
    device: str | None,
    capture_ids: Sequence[UUID],
    *,
    phone: bool,
    owner: UUID,
) -> list[s.StoredCapture]:
    if not device or not capture_ids:
        return []
    query = s.HistoryQuery(capture_ids=list(capture_ids))
    visits = phone_history.rows(db, device, query, phone=phone, owner=owner)
    captures = {row.capture_id for row in visits}
    scans = {row.scan_id for row in visits if row.scan_id}
    found: list[s.StoredCapture] = []
    rows = select(Capture).where(Capture.id.in_(set(capture_ids)), Capture.owner_id == owner)
    for capture in db.scalars(rows):
        if capture.id not in captures and bundle_segments.bundle_of(capture) not in scans:
            continue
        archive = _whole(db, storage, capture)
        if archive is not None:
            found.append(s.StoredCapture(capture_id=capture.id, bytes=archive.bytes))
    return found


def _whole(db: Session, storage: ObjectStorage, capture: Capture) -> CaptureFile | None:
    """The scan's archive, when nothing the phone holds is still needed."""
    if len(capture.files) != 1 or capture.files[0].status is not UploadStatus.COMPLETE:
        return None
    archive = capture.files[0]
    # Until a build has opened the archive, the phone's copy is the only proven one.
    opened = db.scalars(
        select(JobStep.status)
        .join(Job, Job.id == JobStep.job_id)
        .where(Job.capture_id == capture.id, JobStep.ordinal == 0)
    ).all()
    if RunStatus.COMPLETE not in opened:
        return None
    promised = db.execute(
        select(BundleSegment.storage_key, BundleSegment.bytes).where(
            BundleSegment.bundle_id == bundle_segments.bundle_of(capture), BundleSegment.promised
        )
    ).tuples()
    for key, size in [(archive.storage_key, archive.bytes), *promised]:
        held = storage.head_object(key)
        if held is None or held.size != size or size <= 0:
            return None
    return archive
