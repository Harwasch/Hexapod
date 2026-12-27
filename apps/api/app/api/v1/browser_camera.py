"""A browser's own camera joins a place as a live sensor, with no app.

One browser is one sensor in a place: the page keeps a random device id and sends it
on every join, and only its digest (scoped to the place) is stored. The answer is a
sensor room grant, the same kind a phone gets, so the room, the live builder and the
viewers treat the browser like any other sensor (docs/live-protocol.md, browser camera).

`BROWSER_CAMERA` says for whom: `off`, `owner` (the founder's own places only, shown as a
test version) or `on`. Everyone else gets the 404 of a feature that is not there.

A phone needs no sign-in. The owner's screen draws a QR code holding a two-hour place key
(scope `sensor:publish`), good for joining that one place as a camera and for uploading the
recordings it makes there, and for nothing else.
"""

import hashlib
import time
from datetime import datetime, timedelta
from typing import Annotated
from uuid import UUID

import segno
from fastapi import APIRouter, Depends, Request, Response
from pydantic import Field
from sqlalchemy import select

from app.api.deps import DbSession, SettingsDep
from app.api.gate import Caller, caller_of
from app.api.v1.account import own_place
from app.api.v1.scenes import deleted_sensors, mint, operator, scene
from app.models.account import FOUNDER_ACCOUNT_ID
from app.models.scene import Sensor
from app.schemas.base import CamelModel
from app.schemas.capture import CaptureCreate
from app.schemas.scene import Grant
from app.services import browser_scan, captures, handoff, live_wake, place_keys
from app.services.errors import ForbiddenError, NotFoundError

router = APIRouter(tags=["places"])
KIND = "browser"
SCOPE = "sensor:publish"
#: Long enough to walk over and scan, short enough that an old photo of the code is worth nothing.
LINK_TTL = timedelta(hours=2)


class BrowserCameraOffer(CamelModel):
    #: Shown as a test version while it is on for the founder only.
    test: bool


class BrowserCameraLink(BrowserCameraOffer):
    url: str
    qr_svg: str
    expires_at: datetime


class BrowserCameraJoin(CamelModel):
    # crypto.randomUUID() or 22+ url-safe characters, kept in the browser's storage.
    device: str = Field(min_length=16, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    name: str = Field(default="Browser camera", min_length=1, max_length=80)


class BrowserCamera(BrowserCameraOffer):
    sensor_id: UUID
    grant: Grant


class BrowserRecording(CamelModel):
    started_at: datetime
    duration_s: float = Field(ge=0, lt=86400)


class BrowserRecordingUpload(CamelModel):
    capture_id: UUID
    #: Uploads this one capture's files, as the phone upload page's token does.
    token: str


def camera_caller(scene_id: UUID, request: Request, db: DbSession, settings: SettingsDep) -> Caller:
    caller = caller_of(request)
    # The place's owner, not the caller's: support access opens customers' places to us.
    if settings.browser_camera == "off" or (
        settings.browser_camera == "owner" and scene(db, scene_id).owner_id != FOUNDER_ACCOUNT_ID
    ):
        raise NotFoundError("browser camera", scene_id)
    if caller.place_key is not None and SCOPE not in caller.place_key.scopes:
        raise ForbiddenError("This key lacks " + SCOPE + ".")
    return caller


CameraCaller = Annotated[Caller, Depends(camera_caller)]


def device_digest(scene_id: UUID, device: str) -> str:
    # Scoped to the place, so one browser's id links nothing across places.
    return hashlib.sha256(f"{scene_id}:{device}".encode()).hexdigest()


@router.get("/places/{scene_id}/browser-camera", dependencies=operator)
def browser_camera(
    scene_id: UUID, db: DbSession, settings: SettingsDep, caller: CameraCaller
) -> BrowserCameraOffer:
    """Whether this place's owner may add a browser camera. 404 when not."""
    scene(db, scene_id)
    return BrowserCameraOffer(test=settings.browser_camera != "on")


@router.post("/places/{scene_id}/browser-camera/link", dependencies=operator, status_code=201)
def link_browser_camera(
    scene_id: UUID, db: DbSession, settings: SettingsDep, caller: CameraCaller, response: Response
) -> BrowserCameraLink:
    """A QR code that turns the phone scanning it into a camera of this place."""
    response.headers["Cache-Control"] = "no-store"
    if caller.place_key is not None:
        raise ForbiddenError("A camera link cannot make another.")
    place = scene(db, scene_id) if caller.kind == "anonymous" else own_place(db, caller, scene_id)
    row, key = place_keys.issue(
        db,
        owner_id=place.owner_id,
        scene_id=scene_id,
        label="Browser camera",
        scopes=[SCOPE],
        ttl=LINK_TTL,
    )
    db.commit()
    # In the fragment, which no server or log ever sees.
    url = f"{settings.public_web_base.rstrip('/')}/camera.html#{scene_id}/{key}"
    return BrowserCameraLink(
        test=settings.browser_camera != "on",
        url=url,
        qr_svg=segno.make(url, error="m").svg_inline(scale=5, border=2, svgclass="qr-code"),
        expires_at=row.expires_at,
    )


@router.post("/places/{scene_id}/browser-camera", dependencies=operator, status_code=201)
def join_browser_camera(
    scene_id: UUID,
    value: BrowserCameraJoin,
    db: DbSession,
    settings: SettingsDep,
    caller: CameraCaller,
    response: Response,
) -> BrowserCamera:
    response.headers["Cache-Control"] = "no-store"
    scene(db, scene_id, lock=True)
    digest = device_digest(scene_id, value.device)
    row = db.scalar(
        select(Sensor).where(
            Sensor.scene_id == scene_id,
            Sensor.kind == KIND,
            Sensor.device_hash == digest,
            ~Sensor.retired,
            Sensor.id.not_in(deleted_sensors(scene_id)),
        )
    )
    if row is None:
        row = Sensor(
            scene_id=scene_id, name=value.name, kind=KIND, simulated=False, device_hash=digest
        )
        db.add(row)
    else:
        row.name = value.name
    db.flush()
    sensor_id = row.id
    db.commit()
    grant = mint(settings, scene_id, "sensor", sensor_id)
    live_wake.WAKER.nudge(settings)
    return BrowserCamera(sensor_id=sensor_id, grant=grant, test=settings.browser_camera != "on")


@router.post(
    "/places/{scene_id}/browser-camera/{sensor_id}/recordings",
    dependencies=operator,
    status_code=201,
)
def add_browser_recording(
    scene_id: UUID,
    sensor_id: UUID,
    value: BrowserRecording,
    db: DbSession,
    settings: SettingsDep,
    caller: CameraCaller,
    response: Response,
) -> BrowserRecordingUpload:
    """Somewhere to upload one recording. Its build starts when the files have landed."""
    response.headers["Cache-Control"] = "no-store"
    place = scene(db, scene_id)
    sensor = db.get(Sensor, sensor_id)
    if sensor is None or sensor.scene_id != scene_id or sensor.kind != KIND or sensor.retired:
        raise NotFoundError("browser camera", sensor_id)
    capture = captures.create_capture(
        db,
        CaptureCreate(
            name="Browser camera",
            kind="video",
            sensor=KIND,
            captured_at=value.started_at,
            metadata={
                "origin": browser_scan.ORIGIN,
                "sceneId": str(scene_id),
                "sensorId": str(sensor_id),
                "durationS": value.duration_s,
            },
        ),
    )
    capture.owner_id = place.owner_id
    db.commit()
    token = handoff.issue(handoff.key_for(settings), capture.id, now=int(time.time()))
    return BrowserRecordingUpload(capture_id=capture.id, token=token)
