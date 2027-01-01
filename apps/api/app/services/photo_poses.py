"""Overlay the shown build's cameras on a Draw snapshot only."""

from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.scene import PhotoPose, SceneScan, Sensor
from app.schemas.scene import ElementRead, ScanRead, Snapshot
from app.services.relocalize import matrix, pose_of
from app.services.scan_build import Surface, active_scan_owner, shown_build
from app.services.scene_history import hidden_publishers, publisher


def source(db: Session, capture_id: UUID, *, lock: bool = False) -> tuple[SceneScan, UUID]:
    """The current scan, its phone and its organization must still agree."""
    stmt = (
        select(SceneScan)
        .join(Sensor, Sensor.id == SceneScan.sensor_id)
        .where(
            SceneScan.capture_id == capture_id,
            Sensor.scene_id == SceneScan.scene_id,
            ~Sensor.retired,
        )
        .execution_options(populate_existing=True)
    )
    scan = db.scalar(stmt.with_for_update() if lock else stmt)
    if scan:
        owner = active_scan_owner(db, scan, capture_id, lock=lock)
        if owner and str(scan.sensor_id) not in hidden_publishers(
            db, scan.scene_id, include_unregistered=True
        ):
            return scan, owner
    raise ValueError("Photo source unavailable")


def shown_cameras(
    db: Session, scan: SceneScan | ScanRead, elements: list[ElementRead], shown: Surface
) -> dict[int, PhotoPose]:
    """The shown build's camera for each of the scan's photos it has one for, by version."""
    rows = db.scalars(
        select(PhotoPose).where(
            PhotoPose.job_id == shown.job_id,
            PhotoPose.capture_id == scan.capture_id,
            PhotoPose.first == shown.first,
        )
    ).all()
    if not rows:
        return {}
    archive = {r.frame_us: r for r in rows}
    live = {r.device_ms: r for r in rows if r.device_ms is not None}
    indices = {r.frame_index: r for r in rows}
    found = {}
    for e in elements:
        if (
            e.layer != "photo"
            or e.class_name != "keyframe"
            or publisher(e.id) != str(scan.sensor_id)
        ):
            continue
        key = e.id.split(":")[-1]
        if e.frame_us is not None:
            row = archive.get(e.frame_us)
        elif e.source == "capture" and key.startswith("full") and key[4:].isdigit():
            row = indices.get(int(key[4:]))
        else:
            stamp = e.device_ms if e.device_ms is not None else int(key) if key.isdigit() else None
            row = live.get(stamp) if stamp is not None else None
        if row is not None:
            found[e.version] = row
    return found


def finished_cameras(
    db: Session, scan: SceneScan, photos: list[ElementRead]
) -> dict[int, PhotoPose]:
    """The finished model's camera for each photo, in the scan's frame. Empty while the
    scan shows no finished model: a quick one stands on the phone's own path."""
    if scan.capture_id is None or scan.sensor_id is None:
        return {}
    shown = shown_build(db, scan.capture_id)
    if shown is None or shown.first:
        return {}
    cameras = shown_cameras(db, scan, photos, shown)
    return {k: row for k, row in cameras.items() if row.pose and row.lens}


def draw_snapshot(db: Session, snapshot: Snapshot) -> dict[str, Any]:
    elements = {e.version: e.model_dump(by_alias=True, mode="json") for e in snapshot.elements}
    for scan in snapshot.scans:
        if scan.capture_id is None or scan.sensor_id is None:
            continue
        shown = shown_build(db, scan.capture_id, snapshot.elements)
        if not shown:
            continue
        transform = matrix(scan.pose)
        for version, row in shown_cameras(db, scan, snapshot.elements, shown).items():
            if row.status == "rejected":
                del elements[version]
            elif row.pose and row.lens:
                elements[version].update(pose=pose_of(transform @ matrix(row.pose)), lens=row.lens)
    return {
        "scans": [s.model_dump(by_alias=True, mode="json") for s in snapshot.scans],
        "elements": list(elements.values()),
    }
