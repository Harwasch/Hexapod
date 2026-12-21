"""Which parts of a finished scan the server already has from the live stream.

`have` lists archive members the server holds byte for byte, so the phone can
leave them out. Live evidence is stored in derived formats (T2KF keyframes at
preview resolution, v1 mesh packets), never as archive members, so nothing
qualifies today and `have` is empty: the phone uploads the whole archive,
which is always safe. `live` itemizes what did arrive, by stable id and the
phone's own frame clock, for a client that can skip by item.
"""

from uuid import UUID

from sqlalchemy.orm import Session

from app.models.base import utcnow
from app.models.scene import Scene, SceneScan
from app.schemas import scene as s
from app.services.scene_history import visible_elements


def received(db: Session, scan_id: UUID, device: str | None, *, phone: bool) -> s.LiveReceived:
    scan = db.get(SceneScan, scan_id)
    empty = s.LiveReceived()
    if not scan or scan.deleted_at or not scan.sensor_id:
        return empty
    place = db.get(Scene, scan.scene_id)
    if not place or place.deleted_at or (phone and not place.phone_owned):
        return empty
    # Another installation's scan reads as unknown, never as a leak.
    if scan.device_hash and scan.device_hash != device:
        return empty
    now = utcnow()
    sensor = str(scan.sensor_id)
    result = s.LiveReceived()
    for element in visible_elements(db, place.id, now, now):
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


def diff(db: Session, value: s.BundleDiffQuery, device: str | None, *, phone: bool) -> s.BundleDiff:
    return s.BundleDiff(have=[], live=received(db, value.scan_id, device, phone=phone))
