"""Which of a phone's uploaded scans the server can stand in for.

The phone deletes its only copy of the raw recording on this answer, so a scan is
confirmed only while every byte it was made of is in storage right now: its archive,
and each live segment the archive left out because the server vouched for it. The
upload's own "complete" is not enough (`bundle_segments.require_full_archive`).

The archive must also be known to open. A build that finished its first step proves it:
that step joins the live members back in and checks every hash, and its failure is what
asks the phone for the whole recording again. So a scan with a build, or one that relied
on live segments, waits for that step. An older scan with neither is one self-contained
file: its own index is read and its members must lie where that index puts them.
"""

import json
import tarfile
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from app.models import BundleSegment, Capture, Job, JobStep
from app.models.enums import RunStatus, UploadStatus
from app.schemas import scene as s
from app.services import bundle_segments, phone_history
from app.storage import ObjectStorage

MANIFEST = "manifest.json"
MAX_MANIFEST_BYTES = 64 << 20
#: Members whose headers are read back, spread over the archive and always the last one.
SAMPLES = 8
READERS = 8


@dataclass(frozen=True)
class _Claim:
    """What the database says about one scan, read before any storage call."""

    capture_id: UUID
    key: str
    bytes: int
    opened: bool
    segments: tuple[tuple[str, int], ...]


def confirmed(
    db: Session,
    storage: ObjectStorage,
    device: str | None,
    capture_ids: Sequence[UUID],
    *,
    phone: bool,
    owner: UUID,
    named: set[UUID] | None = None,
) -> list[s.StoredCapture]:
    if not device or not capture_ids:
        return []
    query = s.HistoryQuery(capture_ids=list(capture_ids))
    visits = phone_history.rows(db, device, query, phone=phone, owner=owner, named=named)
    captures = {row.capture_id for row in visits}
    scans = {row.scan_id for row in visits if row.scan_id}
    rows = select(Capture).where(
        Capture.id.in_(set(capture_ids)), Capture.owner_id.in_({owner} | (named or set()))
    )
    claims = [
        claim
        for capture in db.scalars(rows).all()
        if capture.id in captures or bundle_segments.bundle_of(capture) in scans
        if (claim := _claim(db, capture)) is not None
    ]
    # Storage reads take seconds. Give the connection back first.
    db.commit()
    return [
        s.StoredCapture(capture_id=claim.capture_id, bytes=claim.bytes)
        for claim in claims
        if _whole(storage, claim)
    ]


def _claim(db: Session, capture: Capture) -> _Claim | None:
    if len(capture.files) != 1 or capture.files[0].status is not UploadStatus.COMPLETE:
        return None
    archive = capture.files[0]
    # A build not yet started has no steps, so it reads as one None here.
    first = db.scalars(
        select(JobStep.status)
        .select_from(Job)
        .outerjoin(JobStep, and_(JobStep.job_id == Job.id, JobStep.ordinal == 0))
        .where(Job.capture_id == capture.id)
    ).all()
    opened = RunStatus.COMPLETE in first
    if not archive.bytes or (first and not opened):
        return None
    promised = db.scalars(
        select(BundleSegment).where(
            BundleSegment.bundle_id == bundle_segments.bundle_of(capture), BundleSegment.promised
        )
    ).all()
    if promised and not opened:
        return None
    return _Claim(
        capture_id=capture.id,
        key=archive.storage_key,
        bytes=archive.bytes,
        opened=opened,
        segments=tuple((row.storage_key, row.bytes) for row in promised),
    )


def _whole(storage: ObjectStorage, claim: _Claim) -> bool:
    for key, size in [(claim.key, claim.bytes), *claim.segments]:
        stored = storage.head_object(key)
        if stored is None or stored.size != size:
            return False
    return claim.opened or _opens(storage, claim)


def _opens(storage: ObjectStorage, claim: _Claim) -> bool:
    """Whether the archive is exactly the one its own index describes.

    The phone writes members in index order, so the index fixes every offset and the
    total size. A layout this cannot explain is not confirmed: a finished build can
    still do that later.
    """
    try:
        index = _header(storage, claim.key, 0)
        if index.name != MANIFEST or not 0 < index.size <= MAX_MANIFEST_BYTES:
            return False
        manifest = json.loads(storage.get_object_range(claim.key, 512, index.size))
        files = [(str(item["path"]), int(item["bytes"])) for item in manifest["files"]]
        names = [name for name, _ in files]
        if manifest["frameLog"] not in names or len(set(names)) != len(names):
            return False
        placed = _layout(files, claim, index.size)
        if placed is None:
            return False
        step = max(1, len(placed) // SAMPLES)
        sample = {*placed[::step], *placed[-1:]}
        with ThreadPoolExecutor(READERS) as pool:
            found = pool.map(lambda item: _header(storage, claim.key, item[0]), sample)
            if any((h.name, h.size) != item[1:] for h, item in zip(found, sample, strict=True)):
                return False
        return storage.get_object_range(claim.key, claim.bytes - 1024, 1024) == bytes(1024)
    except (tarfile.HeaderError, ValueError, KeyError, TypeError):
        return False


def _header(storage: ObjectStorage, key: str, offset: int) -> tarfile.TarInfo:
    return tarfile.TarInfo.frombuf(storage.get_object_range(key, offset, 512), "ascii", "strict")


def _layout(
    files: list[tuple[str, int]], claim: _Claim, index_size: int
) -> list[tuple[int, str, int]] | None:
    """(offset, name, size) of each member, if that adds up to the archive's size.

    A movie sent as pieces does not add up: only a build proves that those join.
    """
    placed: list[tuple[int, str, int]] = []
    offset = 512 + _padded(index_size)
    for name, size in files:
        placed.append((offset, name, size))
        offset += 512 + _padded(size)
    return placed if offset + 1024 == claim.bytes else None


def _padded(size: int) -> int:
    return (size + 511) // 512 * 512
