"""Which of a phone's uploaded scans the server can stand in for.

The phone deletes its only copy of the raw recording on this answer, so a scan is
confirmed only while every byte it was made of is in storage right now: its archive,
and each live segment the archive left out because the server vouched for it. The
upload's own "complete" is not enough (`bundle_segments.require_full_archive`).

The archive must also be known to open. A build that finished its first step proves it.
Most scans never get a build, so without one the archive's own index is read and its
members are checked to lie where that index puts them.
"""

import json
import tarfile
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import BundleSegment, Capture, Job, JobStep
from app.models.enums import RunStatus, UploadStatus
from app.schemas import scene as s
from app.services import bundle_segments, phone_history
from app.storage import ObjectStorage

MANIFEST = "manifest.json"
MOVIE = "rgb.mov"
#: `MoviePiece.size` on the phone: a movie sent live travels as ranges this long.
PIECE = 4 << 20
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
    #: Members those segments hold.
    held: frozenset[str]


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
    rows = select(Capture).where(Capture.id.in_(set(capture_ids)), Capture.owner_id == owner)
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
    first = db.scalars(
        select(JobStep.status)
        .join(Job, Job.id == JobStep.job_id)
        .where(Job.capture_id == capture.id, JobStep.ordinal == 0)
    ).all()
    opened = RunStatus.COMPLETE in first
    # A build that could not open the archive leaves the phone's copy the only good one.
    if not archive.bytes or (RunStatus.ERROR in first and not opened):
        return None
    promised = db.scalars(
        select(BundleSegment).where(
            BundleSegment.bundle_id == bundle_segments.bundle_of(capture), BundleSegment.promised
        )
    ).all()
    return _Claim(
        capture_id=capture.id,
        key=archive.storage_key,
        bytes=archive.bytes,
        opened=opened,
        segments=tuple((row.storage_key, row.bytes) for row in promised),
        held=frozenset(member["path"] for row in promised for member in row.members),
    )


def _whole(storage: ObjectStorage, claim: _Claim) -> bool:
    for key, size in [(claim.key, claim.bytes), *claim.segments]:
        stored = storage.head_object(key)
        if stored is None or stored.size != size:
            return False
    return claim.opened or _opens(storage, claim)


def _opens(storage: ObjectStorage, claim: _Claim) -> bool:
    """Whether the archive is exactly the one its own index describes.

    The phone writes members in index order, so the index, less what the live segments
    hold, fixes every offset and the total size. A layout this cannot explain is not
    confirmed: a finished build can still do that later.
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
    """(offset, name, size) of each member, if that adds up to the archive's size."""
    for split in (False, True):
        placed: list[tuple[int, str, int]] = []
        offset = 512 + _padded(index_size)
        for path, size in files:
            pieces = [(path, size)]
            if split and path == MOVIE:
                pieces = [
                    (f"{MOVIE}.part_{start // PIECE:08d}", min(PIECE, size - start))
                    for start in range(0, size, PIECE)
                ]
            for name, length in pieces:
                if name in claim.held:
                    continue
                placed.append((offset, name, length))
                offset += 512 + _padded(length)
        if offset + 1024 == claim.bytes:
            return placed
    return None


def _padded(size: int) -> int:
    return (size + 511) // 512 * 512
