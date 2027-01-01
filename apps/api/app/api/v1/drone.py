"""Receive only. The ordinary version writer also admits workers and large batches.
This narrow owner route caps the entire request before JSON parsing and calls the
same append under the same place lock. No room token or video stream is needed.
"""

import base64
import hashlib
import io
import math
import struct
from itertools import pairwise
from typing import Annotated
from uuid import UUID, uuid4

import numpy as np
from fastapi import APIRouter, Depends, Query, Request, Response
from PIL import Image
from pydantic import AwareDatetime, Field, StrictBool, StrictFloat, model_validator
from sqlalchemy import Select, select

from app.api import gate
from app.api.deps import DbSession, SettingsDep, require_scene_operator
from app.api.v1 import scenes
from app.api.v1.places import check_target
from app.models import Capture
from app.models.account import FOUNDER_ACCOUNT_ID
from app.models.base import utcnow
from app.models.enums import CaptureKind
from app.models.scene import Element, Scene, SceneScan, Sensor
from app.schemas import scene as s
from app.schemas.base import CamelModel
from app.schemas.capture import CaptureCreate
from app.services import capture_bundles, usage
from app.services.drone_match import Alignment, Recording, match
from app.services.errors import ConflictError, InvalidInputError, NotFoundError
from app.services.ratelimit import RateLimited
from app.services.relocalize import apply, matrix, pose_of

router = APIRouter(
    prefix="/scenes/{scene_id}/drone",
    tags=["scenes"],
    dependencies=[Depends(require_scene_operator)],
)


class DroneStart(CamelModel):
    scan_id: UUID
    spin_scan_id: UUID | None = None
    name: s.Name
    simulated: StrictBool


def place(
    scene_id: UUID, db: DbSession, settings: SettingsDep, request: Request, *, lock: bool
) -> Scene:
    head = scenes.scene(db, scene_id, lock=lock)
    if (
        settings.drone_scans == "off"
        or head.owner_id != gate.creator(request)
        or (settings.drone_scans == "owner" and head.owner_id != FOUNDER_ACCOUNT_ID)
    ):
        raise NotFoundError("drone", scene_id)
    return head


@router.post("")
def start(
    scene_id: UUID, value: DroneStart, db: DbSession, settings: SettingsDep, request: Request
) -> s.ScanRead:
    """Persist scanId before the first attempt. Reuse it across batteries and for the bundle."""
    scenes.lock_scan(db, value.scan_id)
    head = place(scene_id, db, settings, request, lock=True)
    existing = db.get(SceneScan, value.scan_id)
    if existing:
        if existing.scene_id != head.id or existing.deleted_at or not existing.sensor_id:
            raise NotFoundError("scan", value.scan_id)
        sensor = scenes.sensor(db, head.id, existing.sensor_id)
        if (
            sensor.kind != "drone"
            or sensor.simulated != value.simulated
            or sensor.name != value.name
            or existing.previous_scan_id != value.spin_scan_id
        ):
            raise ConflictError("Different scan")
        return s.ScanRead.model_validate(existing)
    if db.scalar(select(Capture.id).where(Capture.slug == f"hex-{value.scan_id}")):
        raise ConflictError("Bundle already in use")
    check_target(db, head, value.simulated)
    scan = SceneScan(
        id=value.scan_id,
        scene_id=head.id,
        sensor_id=uuid4(),
        result="confirmed",
        method="spin",
        joined=True,
        previous_scan_id=value.spin_scan_id,
    )
    if value.spin_scan_id:
        spin = db.get(SceneScan, value.spin_scan_id)
        if not spin or spin.scene_id != head.id or spin.deleted_at or not spin.sensor_id:
            raise NotFoundError("spin", value.spin_scan_id)
        if (
            scenes.sensor(db, head.id, spin.sensor_id).kind != "phone"
            or spin.result not in scenes.REGISTERED
            or spin.placement == "approximate"
        ):
            raise ConflictError("Spin not placed")
        scan.pose, scan.scene_group = spin.pose, spin.scene_group
    elif not value.simulated or head.version or scenes.latest(db, head.id):
        raise ConflictError("Missing spin")
    if head.owner_id != FOUNDER_ACCOUNT_ID:
        usage.spend(db, settings, head.owner_id, "scan")
    db.add(
        Sensor(
            id=scan.sensor_id,
            scene_id=head.id,
            kind="drone",
            name=value.name,
            simulated=value.simulated,
        )
    )
    db.flush()
    db.add(scan)
    scenes.save(db)
    return s.ScanRead.model_validate(scan)


Rigid = Annotated[list[StrictFloat], Field(min_length=7, max_length=7)]


# Five positions a second over the four seconds a slow connection may leave between pictures.
PATH_POINTS = 20
PATH_MS = 4000
AHEAD_POINTS = 12


Spot = Annotated[
    list[Annotated[StrictFloat, Field(ge=-2000, le=2000)]], Field(min_length=3, max_length=3)
]


class PathPoint(CamelModel):
    device_ms: int = Field(ge=0, le=2**53 - 1, strict=True)
    body: Rigid


class DroneFrame(s.FlightState):
    sensor_id: UUID
    device_ms: int = Field(ge=0, le=2**53 - 1, strict=True)
    camera: Rigid | None = None
    body: Rigid | None = None
    # Measured positions since the picture before, oldest first, without this picture's own.
    path: list[PathPoint] | None = Field(
        default=None, min_length=1, max_length=PATH_POINTS, exclude_if=lambda v: v is None
    )
    # The way the phone's guard accepted last, nearest first. Only to draw it.
    ahead: list[Spot] | None = Field(
        default=None, min_length=1, max_length=AHEAD_POINTS, exclude_if=lambda v: v is None
    )
    seconds_left: int | None = Field(
        default=None, ge=0, le=7200, strict=True, exclude_if=lambda v: v is None
    )
    preview_base64: str | None = Field(default=None, min_length=4, max_length=178_000)

    @model_validator(mode="after")
    def measured(self) -> "DroneFrame":
        path = self.path or []
        for pose in (self.camera, self.body, *(p.body for p in path)):
            if pose and not (
                max(map(abs, pose[:3])) <= 2000
                and abs(math.hypot(*pose[3:]) - 1) <= 0.001
                and all(map(math.isfinite, pose))
            ):
                raise ValueError("Invalid rigid pose")
        if self.tracking == "locked":
            if not self.camera or not self.body or not self.preview_base64:
                raise ValueError("Incomplete picture")
        elif self.camera or self.body or self.preview_base64 or path:
            raise ValueError("Untrusted pose")
        if (self.ahead or self.seconds_left is not None) and (
            self.tracking != "locked" or self.flight != "flying"
        ):
            raise ValueError("Nowhere to go")
        times = [*(p.device_ms for p in path), self.device_ms]
        if self.device_ms - times[0] > PATH_MS or any(b <= a for a, b in pairwise(times)):
            raise ValueError("Unordered path")
        return self


def read_patch(encoded: str, pose: list[float]) -> tuple[list[float], list[float]]:
    try:
        patch = base64.b64decode(encoded, validate=True)
        tag, w, h, fx, fy, cx, cy = struct.unpack_from("<4sHH4f", patch)
        if not (
            tag == b"T2KF"
            and 0 < w <= 160
            and 0 < h <= 120
            and 0.1 <= fx <= 10
            and 0.1 <= fy <= 10
            and 0 <= cx <= 1
            and 0 <= cy <= 1
        ):
            raise ValueError
        mm = np.frombuffer(patch, "<u2", w * h, 24).reshape(h, w)
        y, x = np.nonzero((mm >= 150) & (mm <= 10000))
        jpeg = patch[24 + 2 * w * h :]
        if not len(x) or not jpeg.endswith(b"\xff\xd9"):
            raise ValueError
        with Image.open(io.BytesIO(jpeg), formats=["JPEG"]) as photo:
            if max(photo.size) > 2048 or photo.getexif().get(274, 1) != 1:
                raise ValueError
            photo.load()
    except (ValueError, OSError, struct.error, Image.DecompressionBombError, SyntaxError) as exc:
        raise InvalidInputError("Invalid T2KF") from exc
    z = mm[y, x] * 0.001
    xyz = apply(
        matrix(pose),
        np.column_stack((((x + 0.5) / w - cx) * z / fx, (cy - (y + 0.5) / h) * z / fy, -z)),
    )
    return [fx, fy, cx, cy], [*xyz.min(0), *xyz.max(0)]


def flight(db: DbSession, head: Scene, sensor_id: UUID) -> SceneScan:
    sensor = scenes.sensor(db, head.id, sensor_id)
    scan = db.scalar(
        select(SceneScan).where(SceneScan.sensor_id == sensor_id, SceneScan.scene_id == head.id)
    )
    if sensor.kind != "drone" or not scan:
        raise NotFoundError("drone", sensor_id)
    return scan


def log_rows(head: Scene, sensor_id: UUID) -> Select[tuple[Element]]:
    return (
        select(Element)
        .where(
            Element.scene_id == head.id,
            Element.id.like(f"kf:{sensor_id}:d%"),
            Element.data.has_key("drone"),
        )
        .order_by(Element.version.desc())
    )


def observation(row: Element) -> s.ElementRead:
    return s.ElementRead(
        **row.data, version=row.version, created_at=row.created_at, superseded_at=None
    )


@router.post("/versions")
def receive(
    scene_id: UUID, value: DroneFrame, db: DbSession, settings: SettingsDep, request: Request
) -> s.ElementRead:
    head = place(scene_id, db, settings, request, lock=True)
    sid = value.sensor_id
    scan = flight(db, head, sid)
    now = utcnow()
    digest = hashlib.sha256(value.model_dump_json().encode()).hexdigest()
    key = f"kf:{sid}:d{value.sequence}"
    rows = log_rows(head, sid)
    prior = db.scalar(rows.where(Element.id == key).limit(1))
    if prior:
        if prior.data["drone"]["digest"] != digest:
            raise ConflictError("Sequence reused")
        return observation(prior)
    if scan.stopped_at:
        raise ConflictError("Scan stopped")
    last = db.scalar(rows.limit(1))
    if last:
        previous = last.data["drone"]
        if (
            value.sequence <= previous["sequence"]
            or value.captured_ms <= previous["captured_ms"]
            or value.leg < previous["leg"]
            or value.leg > previous["leg"] + 1
            or (value.leg == previous["leg"] and value.device_ms <= last.data["device_ms"])
        ):
            raise ConflictError("Out of order")
        # 180 kB including JSON every 0.96 s = 1.5 Mbit/s. No client clock can refill this.
        elapsed = (now - last.created_at).total_seconds()
        if elapsed < 0.96:
            raise RateLimited(0.96 - elapsed)
    if not -1000 <= now.timestamp() * 1000 - value.captured_ms <= 3500:
        raise ConflictError("Stale or future picture")
    lens = relative = path = ahead = None
    pose = scan.pose
    bounds = pose[:3] * 2
    if value.camera and value.body and value.preview_base64:
        camera = matrix(value.camera)
        pose = pose_of(matrix(scan.pose) @ camera)
        seen = np.linalg.inv(camera)
        relative = pose_of(seen @ matrix(value.body))
        # A new battery starts again on the ground. Never draw a way there.
        if value.path and last and value.leg == last.data["drone"]["leg"]:
            path = [
                s.DronePathPoint(
                    device_ms=p.device_ms, body_from_camera=pose_of(seen @ matrix(p.body))
                )
                for p in value.path
                if p.device_ms > last.data["device_ms"]
            ] or None
        if value.ahead:
            ahead = [(seen @ [*p, 1])[:3].tolist() for p in value.ahead]
        lens, bounds = read_patch(value.preview_base64, pose)
    state = s.DroneObservation(
        **value.model_dump(include=set(s.FlightState.model_fields)),
        body_from_camera=relative,
        path=path,
        ahead=ahead,
        seconds_left=value.seconds_left,
        intrinsics=lens,
        digest=digest,
    )
    element = s.ElementCreate(
        id=key,
        class_name="keyframe" if lens else "telemetry",
        layer="photo" if lens else "drone",
        pose=pose,
        bounds=bounds,
        provenance="observed" if lens else "unknown",
        evidence_refs=[str(sid), str(scan.id)],
        device_ms=value.device_ms,
        source="live",
        drone=state,
    )
    rev = scenes.append(
        db,
        head,
        s.RevisionCreate(
            op="upsert", element=element, expected_version=0, preview_base64=value.preview_base64
        ),
        now,
    )
    scenes.save(db)
    return s.ElementRead(
        **element.model_dump(), version=rev.version, created_at=now, superseded_at=None
    )


class FlightLog(CamelModel):
    now: AwareDatetime
    stopped: bool
    frames: list[s.ElementRead]


@router.get("/{sensor_id}")
def recent(
    scene_id: UUID,
    sensor_id: UUID,
    db: DbSession,
    settings: SettingsDep,
    request: Request,
    response: Response,
    after: Annotated[int, Query(ge=0, le=2**31 - 1)] = 0,
) -> FlightLog:
    head = place(scene_id, db, settings, request, lock=False)
    scan = flight(db, head, sensor_id)
    response.headers["Cache-Control"] = "no-store"
    rows = db.scalars(log_rows(head, sensor_id).where(Element.version > after).limit(64))
    return FlightLog(
        now=utcnow(),
        stopped=scan.stopped_at is not None,
        frames=[observation(row) for row in rows][::-1],
    )


class DroneFiles(CamelModel):
    scan_id: UUID
    sensor_id: UUID
    clips: list[Recording] = Field(min_length=1, max_length=64)


class DroneUpload(CamelModel):
    capture_id: UUID
    clips: list[Alignment]


@router.post("/match")
def match_files(
    scene_id: UUID, value: DroneFiles, db: DbSession, settings: SettingsDep, request: Request
) -> DroneUpload:
    """After the final flight, on Wi-Fi. Verify each independent clock and
    open one ordinary capture.hexcap upload, atomically with closing the log.
    The caller pairs the original video frames with logIndices in frames.jsonl.
    """
    place(scene_id, db, settings, request, lock=False)
    if sum(len(c.pts_us) + len(c.log_us) for c in value.clips) > 500_000:
        raise InvalidInputError("Recording too large")
    aligned = [match(c) for c in value.clips]
    if len({c.sha256 for c in value.clips}) != len(aligned):
        raise InvalidInputError("Repeated recording")
    for a, b, x, y in zip(value.clips, value.clips[1:], aligned, aligned[1:], strict=False):
        if b.leg < a.leg or (
            a.leg == b.leg and a.log_us[x.log_indices[-1]] >= b.log_us[y.log_indices[0]]
        ):
            raise InvalidInputError("Overlapping or reordered recordings")
    digest = hashlib.sha256(value.model_dump_json().encode()).hexdigest()
    scenes.lock_scan(db, value.scan_id)
    head = place(scene_id, db, settings, request, lock=True)
    scan = flight(db, head, value.sensor_id)
    if scan.id != value.scan_id:
        raise NotFoundError("scan", value.scan_id)
    if scan.capture_id:
        prior = db.get(Capture, scan.capture_id)
        if (
            not prior
            or prior.owner_id != head.owner_id
            or prior.metadata_.get("flightLog") != digest
        ):
            raise ConflictError("Recording changed")
        return DroneUpload(capture_id=prior.id, clips=aligned)
    # Offline legs are fine. Every leg that did come over the live link must
    # be represented, and share the same monotonic time range.
    ranges: dict[int, list[tuple[int, int]]] = {}
    for clip, mapping in zip(value.clips, aligned, strict=True):
        ranges.setdefault(clip.leg, []).append(
            (
                clip.log_us[mapping.log_indices[0]] // 1000,
                clip.log_us[mapping.log_indices[-1]] // 1000,
            )
        )
    seen: set[int] = set()
    overlaps: set[int] = set()
    for row in db.scalars(log_rows(head, value.sensor_id)):
        if row.data["class_name"] != "keyframe":
            continue
        leg = row.data["drone"]["leg"]
        seen.add(leg)
        if any(lo <= row.data["device_ms"] <= hi for lo, hi in ranges.get(leg, [])):
            overlaps.add(leg)
    if seen - overlaps:
        raise ConflictError("Recording does not overlap a flight")
    sensor = scenes.sensor(db, head.id, value.sensor_id)
    scan.stopped_at = scan.stopped_at or utcnow()
    payload = CaptureCreate(
        name=sensor.name,
        kind=CaptureKind.VIDEO,
        sensor="drone",
        metadata={
            "flightLog": digest,
            "simulated": sensor.simulated,
            "recordings": [c.model_dump(exclude={"log_indices"}, by_alias=True) for c in aligned],
        },
    )
    capture = capture_bundles.begin(db, scan.id, payload, owner=head.owner_id, matched_drone=True)
    return DroneUpload(capture_id=capture.id, clips=aligned)
