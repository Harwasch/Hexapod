"""Which parts of a finished scan the server already has from the live stream.

`have` lists archive members the server holds byte for byte, so the phone can
leave them out: the finished members it uploaded as live segments while the scan
was recording (`bundle_segments`). The preview stream's own evidence (T2KF
keyframes at preview resolution, v1 mesh packets) is derived and lossy, so it never
counts as a member. `live` itemizes that evidence by stable id and the phone's own
frame clock.
"""

import time
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models import Capture, CaptureDevice
from app.models.base import utcnow
from app.models.scene import Scene, SceneScan
from app.schemas import scene as s
from app.services import bundle_segments, phone_access
from app.services.scene_history import visible_elements
from app.storage import ObjectStorage


def owned_scan(db: Session, scan_id: UUID, device: str | None, *, phone: bool) -> SceneScan | None:
    """The live scan this caller may read and add to, or None."""
    scan = db.get(SceneScan, scan_id)
    if not scan or scan.deleted_at:
        return None
    place = db.get(Scene, scan.scene_id)
    if not place or place.deleted_at or (phone and not place.phone_owned):
        return None
    # Another installation's scan reads as unknown, never as a leak.
    if scan.device_hash and scan.device_hash != device:
        return None
    return scan


def owns_segments(db: Session, bundle_id: UUID, device: str | None, *, phone: bool) -> bool:
    # Serialize registrations (including the count limit) with claims and admission.
    # Older phones without installation identity can always send a full archive.
    db.get(SceneScan, bundle_id, with_for_update=True, populate_existing=True)
    scan = owned_scan(db, bundle_id, device, phone=phone)
    if scan is None or (phone and (not device or scan.device_hash != device)):
        return False
    archives = (
        select(Capture, CaptureDevice.device_hash)
        .outerjoin(CaptureDevice)
        .where(or_(Capture.slug == f"hex-{bundle_id}", Capture.id == scan.capture_id))
    )
    # A bundle whose promised segments were lost takes full archives only.
    return all(
        (not phone or (capture.metadata_ or {}).get("origin") == phone_access.ORIGIN)
        and bound == device
        and not bundle_segments.full_archive_required(capture)
        for capture, bound in db.execute(archives).tuples()
    )


def received(db: Session, scan_id: UUID, device: str | None, *, phone: bool) -> s.LiveReceived:
    scan = owned_scan(db, scan_id, device, phone=phone)
    empty = s.LiveReceived()
    if not scan or not scan.sensor_id:
        return empty
    now = utcnow()
    sensor = str(scan.sensor_id)
    result = s.LiveReceived()
    for element in visible_elements(db, scan.scene_id, now, now):
        parts = element.id.split(":")
        if len(parts) != 3 or parts[1] != sensor:
            continue
        if parts[0] == "kf" and element.class_name == "keyframe":
            ms = int(parts[2]) if parts[2].isdigit() else None
            result.keyframes.append(s.LiveKeyframe(id=element.id, ms=ms, version=element.version))
            if ms is not None:
                result.depth_frames.append(ms)
        elif parts[0] == "mesh" and parts[2].isdigit():
            result.mesh_chunks.append(
                s.LiveChunk(id=element.id, anchor=int(parts[2]), version=element.version)
            )
    return result


def held(
    db: Session,
    storage: ObjectStorage,
    bundle_id: UUID,
    files: list[s.BundleMember],
    device: str | None,
    *,
    phone: bool,
) -> list[s.BundleMember]:
    """Offered members the server stores byte for byte from this scan's live segments."""
    if not files or not owns_segments(db, bundle_id, device, phone=phone):
        return []
    # Leave room inside the phone's 15s diff timeout for the reply. A slow
    # bucket just leaves more members to send after Stop.
    deadline = time.monotonic() + 10
    offered = {(f.path, f.bytes, f.sha256) for f in files if f.sha256}
    paths = {name for name, _, _ in offered}
    stored: set[tuple[str, int, str]] = set()
    segments = bundle_segments.complete(db, bundle_id, device, lock=True)
    # Pin optional photos for later rebuilds. Never spend the archive diff's
    # storage deadline downloading JPEGs, or vouch for them as archive bytes.
    photos = [segment for segment in segments if bundle_segments.is_photo(segment)]
    pin = bundle_segments.usable_photos(len(photos))
    if pin:
        for segment in photos:
            segment.promised = True
    for segment in segments:
        if bundle_segments.is_photo(segment):
            continue
        if not any(m["path"] in paths for m in segment.members):
            continue
        if all("sha256" in m for m in segment.members):
            checked = {(m["path"], m["bytes"], m["sha256"]) for m in segment.members}
        elif time.monotonic() < deadline:
            checked = bundle_segments.verified(storage, segment)
        else:
            continue
        matched = checked.intersection(offered)
        if matched - stored:
            segment.promised = True
            stored.update(matched)
    # Commit the promise before a sweep can see these rows again.
    if stored or pin:
        db.commit()
    return [f for f in files if f.sha256 and (f.path, f.bytes, f.sha256) in stored]


def diff(
    db: Session,
    storage: ObjectStorage,
    bundle_id: UUID,
    value: s.BundleDiffQuery,
    device: str | None,
    *,
    phone: bool,
) -> s.BundleDiff:
    # The bundle id is the scan id. A query naming another scan holds nothing.
    if value.scan_id != bundle_id:
        return s.BundleDiff(have=[], live=s.LiveReceived())
    return s.BundleDiff(
        have=held(db, storage, bundle_id, value.files, device, phone=phone),
        live=received(db, value.scan_id, device, phone=phone),
    )
