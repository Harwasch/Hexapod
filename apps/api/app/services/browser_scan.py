"""A finished browser recording becomes a scan of its place, and its 3D build starts.

The page uploads its poses (when it measured any) and then the recording, as one capture
naming the place and the sensor it streamed as. The scan exists from the moment the
recording's upload begins, so the place shows how far that is; it is `pending` and has no
sensor, so nothing builds on it. When the last file lands it becomes a scan like a phone's
and gets one `browser-mesh` run
(tools/pipeline/recipes/browser-mesh.yaml), which publishes through the same path as the
phone's automatic build (app/worker/mesh_publish.py).

The run is given the camera's live track, one pose per kept keyframe, because the
pictures alone say nothing about size (tools/pipeline/browser_track.py).
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid5

from fastapi import BackgroundTasks
from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Capture
from app.models.account import FOUNDER_ACCOUNT_ID, GUEST_ACCOUNT_ID
from app.models.base import utcnow
from app.models.enums import UploadStatus
from app.models.scene import Scene, SceneScan, Sensor
from app.schemas.job import JobCreate
from app.services import jobs, place_graph, usage, worker_wake
from app.services.errors import ConflictError, InvalidInputError, NotFoundError
from app.services.ratelimit import RateLimited
from app.services.relocalize import matrix
from app.services.scene_history import publisher, visible_elements

logger = logging.getLogger(__name__)

ORIGIN = "browser-camera"
KIND = "browser"
RECIPE = "browser-mesh"
#: `SceneScan.method` until the recording is stored.
UPLOADING = "browser-upload"
#: An upload silent for this long is over: the page that sent it is closed.
SILENT = timedelta(minutes=5)
#: Live poses handed to the run, spread over the recording.
MAX_POSES = 400
#: A browser scan is placed by a track that is only estimated.
UNCERTAINTY_M = 0.5
UNCERTAINTY_DEG = 10.0


def _id(metadata: dict[str, Any], key: str) -> UUID:
    try:
        return UUID(str(metadata[key]))
    except (KeyError, ValueError) as error:
        raise InvalidInputError(f"browser recording names no {key}") from error


def recorded(capture: Capture) -> tuple[datetime, datetime]:
    """When the recording began and ended, on the browser's clock."""
    if capture.captured_at is None:
        raise InvalidInputError("browser recording has no start time")
    seconds = (capture.metadata_ or {}).get("durationS")
    length = 0.0
    if isinstance(seconds, int | float) and 0 < seconds < 86400:
        length = float(seconds)
    return capture.captured_at, capture.captured_at + timedelta(seconds=length)


def track(db: Session, scene_id: UUID, sensor_id: UUID, start: datetime) -> list[dict[str, Any]]:
    """The sensor's live cameras: seconds after `start`, camera to place, row-major."""
    now = utcnow()
    began = start.timestamp() * 1000
    rows: list[dict[str, Any]] = []
    for element in visible_elements(
        db, scene_id, now, now, include_unregistered=True, layer="photo", class_name="keyframe"
    ):
        if publisher(element.id) != str(sensor_id) or element.device_ms is None or not element.pose:
            continue
        t = (element.device_ms - began) / 1000
        if t >= 0:
            values = matrix(list(element.pose)).ravel()
            rows.append({"t": round(t, 3), "c2w": [round(float(v), 5) for v in values]})
    rows.sort(key=lambda row: float(row["t"]))
    if len(rows) > MAX_POSES:
        step = (len(rows) - 1) / (MAX_POSES - 1)
        rows = [rows[round(i * step)] for i in range(MAX_POSES)]
    return rows


def recordings_of(scene_id: UUID) -> Select[tuple[Capture]]:
    """Every browser recording made for a place, whether or not it was finished."""
    return select(Capture).where(
        Capture.metadata_["origin"].astext == ORIGIN,
        Capture.metadata_["sceneId"].astext == str(scene_id),
    )


def allowed(settings: Settings, owner_id: UUID) -> bool:
    """Whether a browser may be a camera of this account's places."""
    if owner_id == GUEST_ACCOUNT_ID:
        return settings.guest_scans
    return settings.browser_camera == "on" or (
        settings.browser_camera == "owner" and owner_id == FOUNDER_ACCOUNT_ID
    )


def _place_of(db: Session, settings: Settings, capture: Capture) -> Scene | None:
    """The recording's place, locked, or None where browsers may not be cameras."""
    from app.api.v1.scenes import scene

    place = scene(db, _id(capture.metadata_ or {}, "sceneId"), lock=True)
    # The place's lock serializes two completions of one capture, and a visitor's sign-up.
    db.refresh(capture)
    # The page named the place in the capture's metadata, which any signed-in uploader can write.
    if capture.owner_id != place.owner_id:
        raise NotFoundError("scene", place.id)
    return place if allowed(settings, place.owner_id) else None


def _new_scan(place: Scene, capture: Capture) -> SceneScan:
    start, end = recorded(capture)
    return SceneScan(
        scene_id=place.id,
        started_at=start,
        stopped_at=end,
        joined=True,
        result="pending",
        method=UPLOADING,
        capture_id=capture.id,
    )


def recording_started(db: Session, settings: Settings, capture_id: UUID) -> SceneScan | None:
    """The scan of a recording whose upload begins. Trying again after a failure uploads the
    same recording as another capture: it takes the first try's scan over."""
    capture = db.get(Capture, capture_id)
    if capture is None:
        return None
    place = _place_of(db, settings, capture)
    if place is None or db.scalar(select(SceneScan.id).where(SceneScan.capture_id == capture_id)):
        return None
    sensor_id = str(_id(capture.metadata_ or {}, "sensorId"))
    again = select(SceneScan).join(Capture, Capture.id == SceneScan.capture_id)
    scan = db.scalar(
        again.where(
            SceneScan.scene_id == place.id,
            SceneScan.method == UPLOADING,
            SceneScan.started_at == capture.captured_at,
            SceneScan.deleted_at.is_(None),
            Capture.metadata_["sensorId"].astext == sensor_id,
        ).limit(1)
    )
    if scan is None:
        scan = _new_scan(place, capture)
        db.add(scan)
    else:
        scan.capture_id = capture_id
        scan.upload_fraction = scan.upload_bytes_per_second = None
        scan.upload_confirmed_bytes = scan.upload_reported_at = None
    db.commit()
    return scan


def recording_ready(
    db: Session, settings: Settings, capture_id: UUID, background: BackgroundTasks
) -> SceneScan | None:
    """Make the scan once every file of a browser recording is stored, and start its build.
    At most once. A visitor's scan waits for them to sign up (guest_scans.claim)."""
    capture = db.get(Capture, capture_id)
    if capture is None:
        return None
    metadata = capture.metadata_ or {}
    place = _place_of(db, settings, capture)
    if place is None:
        return None
    scan = db.scalar(
        select(SceneScan)
        .where(SceneScan.capture_id == capture_id)
        .execution_options(populate_existing=True)
    )
    # Made already, or deleted while it uploaded.
    if scan is not None and (scan.method != UPLOADING or scan.deleted_at is not None):
        return None
    done = [f.filename for f in capture.files if f.status is UploadStatus.COMPLETE]
    waiting = any(
        f.status in (UploadStatus.NOT_STARTED, UploadStatus.IN_PROGRESS) for f in capture.files
    )
    if waiting or not any(name.startswith("recording.") for name in done):
        return None
    sensor = db.get(Sensor, _id(metadata, "sensorId"))
    if sensor is None or sensor.scene_id != place.id or sensor.kind != KIND or sensor.retired:
        raise NotFoundError("browser camera", metadata.get("sensorId"))
    if db.scalar(select(SceneScan.id).where(SceneScan.sensor_id == sensor.id)):
        # One scan per sensor, and a sensor's mesh replaces its last one. A second
        # recording by the same browser is another scan, so it publishes as its own.
        sensor = Sensor(scene_id=place.id, name=sensor.name, kind=KIND, simulated=sensor.simulated)
        db.add(sensor)
        db.flush()
    founding = not place_graph.place_scans(db, place.id)
    if scan is None:
        scan = _new_scan(place, capture)
        db.add(scan)
    scan.sensor_id = sensor.id
    scan.result = "new" if founding else "approximate"
    scan.method = "origin" if founding else "browser-track"
    scan.placement = "locked" if founding else "approximate"
    scan.uncertainty_m = None if founding else UNCERTAINTY_M
    scan.uncertainty_deg = None if founding else UNCERTAINTY_DEG
    scan.quality = "auto"
    db.flush()
    scan.scene_group = scan.id
    if place.owner_id == GUEST_ACCOUNT_ID:
        db.commit()
    else:
        start_build(db, settings, place, scan, background)
    return scan


def start_build(
    db: Session, settings: Settings, place: Scene, scan: SceneScan, background: BackgroundTasks
) -> None:
    """Queue a stored recording's one build. Commits. A customer past their daily builds
    keeps the scan without it."""
    capture = db.get_one(Capture, scan.capture_id)
    person = capture.build_person_id if settings.organizations else None
    exempt = place.owner_id == FOUNDER_ACCOUNT_ID
    if exempt and person:
        from app.models.account import Membership

        membership = db.get(Membership, (place.owner_id, person))
        exempt = membership is not None and membership.role == "owner"
    if not exempt:
        try:
            usage.spend(db, settings, place.owner_id, "build", person_id=person)
        except RateLimited:
            logger.info("Browser recording %s kept unbuilt: daily builds used", capture.id)
            db.commit()
            return
    # The sensor it streamed as: a second recording's scan has a sensor of its own.
    poses = track(db, place.id, _id(capture.metadata_ or {}, "sensorId"), scan.started_at)
    scan.build_job_id = uuid5(capture.id, RECIPE)
    try:
        # The job's FK is deferred, so the scan and its run commit together.
        jobs.create_job(
            db,
            capture.id,
            JobCreate(recipe=RECIPE, params={"pose": {"track": poses}}),
            job_id=scan.build_job_id,
        )
    except ConflictError:
        db.rollback()
        raise
    worker_wake.schedule(background)
    logger.info("Browser recording %s queued with %d live poses", capture.id, len(poses))
