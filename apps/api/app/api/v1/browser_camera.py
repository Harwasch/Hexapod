"""A browser's own camera joins a place as a live sensor, with no app.

One browser is one sensor in a place: the page keeps a random device id and sends it
on every join, and only its digest (scoped to the place) is stored. The answer is a
sensor room grant, the same kind a phone gets, so the room, the live builder and the
viewers treat the browser like any other sensor (docs/live-protocol.md, browser camera).

`BROWSER_CAMERA` says for whom: `off`, `owner` (the founder's own places only, shown as a
test version) or `on`. `GUEST_SCANS` says it for a visitor's place. Everyone else gets the
404 of a feature that is not there.

A phone needs no sign-in. The screen draws one QR code: a link to /scan that the iPhone app
opens where it is installed, by the pairing code in it, and any other phone's browser opens
with the two-hour place key in it. That key joins the one place as a camera and uploads its
recordings, and sees the place only if nothing was in it when the code was drawn.
"""

import hashlib
import time
from datetime import datetime, timedelta
from typing import Annotated, Any
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, Request, Response
from pydantic import Field
from sqlalchemy import select

from app.api.deps import DbSession, SettingsDep
from app.api.gate import Caller, caller_of, creator, lock_member
from app.api.v1.account import own_place
from app.api.v1.scenes import mint, operator, scene
from app.config import Settings
from app.models.account import FOUNDER_ACCOUNT_ID, GUEST_ACCOUNT_ID
from app.models.scene import Scene, Sensor
from app.schemas.base import CamelModel
from app.schemas.capture import CaptureCreate
from app.schemas.scene import Grant
from app.services import (
    browser_scan,
    captures,
    consents,
    guest_scans,
    handoff,
    live_wake,
    place_keys,
    place_pairing,
    usage,
)
from app.services.errors import ForbiddenError, NotFoundError
from app.services.scene_history import deleted_sensors

router = APIRouter(tags=["places"])
KIND = "browser"
#: Long enough to walk over and scan, short enough that an old photo of the code is worth nothing.
LINK_TTL = timedelta(hours=2)


class BrowserCameraOffer(CamelModel):
    #: Shown as a test version while it is on for the founder only.
    test: bool
    #: A visitor's place: deleted after a day unless someone signs up and claims it.
    guest: bool = False


class BrowserCameraLink(BrowserCameraOffer):
    url: str
    qr_svg: str
    #: When the link needs renewing: the app's code in it, else the page's key.
    expires_at: datetime
    #: For typing into the app by hand. None where the app cannot join (an operator place).
    code: str | None = None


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
    if not browser_scan.allowed(settings, scene(db, scene_id).owner_id):
        raise NotFoundError("browser camera", scene_id)
    return caller


CameraCaller = Annotated[Caller, Depends(camera_caller)]


def offer(settings: Settings, place: Scene) -> dict[str, bool]:
    return {
        "test": settings.browser_camera == "owner" and place.owner_id == FOUNDER_ACCOUNT_ID,
        "guest": place.owner_id == GUEST_ACCOUNT_ID,
    }


def device_digest(scene_id: UUID, device: str) -> str:
    # Scoped to the place, so one browser's id links nothing across places.
    return hashlib.sha256(f"{scene_id}:{device}".encode()).hexdigest()


@router.get("/places/{scene_id}/browser-camera", dependencies=operator)
def browser_camera(
    scene_id: UUID, db: DbSession, settings: SettingsDep, caller: CameraCaller
) -> BrowserCameraOffer:
    """Whether this place's owner may add a browser camera. 404 when not."""
    return BrowserCameraOffer(**offer(settings, scene(db, scene_id)))


@router.post("/places/{scene_id}/browser-camera/link", dependencies=operator, status_code=201)
def link_browser_camera(
    scene_id: UUID, db: DbSession, settings: SettingsDep, caller: CameraCaller, response: Response
) -> BrowserCameraLink:
    """A QR code that turns the phone scanning it into a camera of this place."""
    response.headers["Cache-Control"] = "no-store"
    if caller.kind == "anonymous" or caller.place_key is not None:
        # A place key with camera:link, which only the visitor who made the place holds.
        place = scene(db, scene_id, lock=True)
    else:
        own_place(db, caller, scene_id)
        place = scene(db, scene_id, lock=True)
    scopes = [guest_scans.CAMERA]
    if place.owner_id == GUEST_ACCOUNT_ID or place.version == 0:
        # Nothing there yet: the phone that scans it may see what it made. A place that
        # already holds something is not shown to whoever holds the code.
        scopes.append(guest_scans.VIEW)
    if db.info.get("camera_parent"):
        _, expires, key = place_keys.pinned_camera(db)
    else:
        row, key = place_keys.issue(
            db,
            owner_id=place.owner_id,
            scene_id=scene_id,
            label="Browser camera",
            scopes=scopes,
            ttl=LINK_TTL,
        )
        expires = row.expires_at
    code = None
    if place.phone_owned:
        code, expires = place_pairing.issue(db, place)
    db.commit()
    # In the fragment, which no server or log ever sees. The iPhone app opens this address
    # itself where it is installed and takes the code; any other phone gets the page. A place
    # the app cannot join has no code, so its link names the same page by a path the app
    # does not open.
    page = "scan" if code else "camera.html"
    url = f"{settings.public_web_base.rstrip('/')}/{page}#{scene_id}/{key}"
    if code:
        url += "/" + code
    return BrowserCameraLink(
        **offer(settings, place),
        url=url,
        qr_svg=place_pairing.qr(url),
        expires_at=expires,
        code=place_pairing.display(code) if code else None,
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
    place = scene(db, scene_id, lock=True)
    guest_scans.admit_camera(db, settings, place)
    if not caller.person_id:
        consents.record_guest(db, settings, place.id, "web")
    digest = device_digest(scene_id, value.device)
    row = db.scalar(
        select(Sensor).where(
            Sensor.scene_id == scene_id,
            Sensor.kind == KIND,
            Sensor.device_hash == digest,
            ~Sensor.retired,
            Sensor.id.not_in(deleted_sensors(db, scene_id)),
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
    return BrowserCamera(sensor_id=sensor_id, grant=grant, **offer(settings, place))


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
    sensor = db.scalar(
        select(Sensor).where(
            Sensor.id == sensor_id, Sensor.id.not_in(deleted_sensors(db, scene_id))
        )
    )
    if sensor is None or sensor.scene_id != scene_id or sensor.kind != KIND or sensor.retired:
        raise NotFoundError("browser camera", sensor_id)
    guest_scans.admit_recording(db, place)
    if settings.billing != "off" and place.owner_id not in (GUEST_ACCOUNT_ID, FOUNDER_ACCOUNT_ID):
        usage.spend(db, settings, place.owner_id, "scan")
    if settings.rights and not caller.person_id:
        scene(db, place.id, lock=True)
        consents.record_guest(db, settings, place.id, "web")
    capture = captures.create_capture(
        db,
        CaptureCreate(
            name="Browser camera",
            slug=f"browser-camera-{uuid4().hex}" if settings.tenant_rls else None,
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
        owner=place.owner_id if settings.tenant_rls else FOUNDER_ACCOUNT_ID,
    )
    capture.owner_id = place.owner_id
    if settings.organizations:
        capture.build_person_id = (
            caller.place_key.issued_by if caller.place_key else caller.person_id
        )
    db.commit()
    token = handoff.issue(handoff.key_for(settings), capture.id, now=int(time.time()))
    return BrowserRecordingUpload(capture_id=capture.id, token=token)


guests = APIRouter(prefix="/guest-scans", tags=["places"])
TOO_MANY: dict[int | str, dict[str, Any]] = {
    429: {"description": "Too many visitor scans, from here or today; see Retry-After"}
}


class GuestScan(CamelModel):
    place_id: UUID
    #: Opens this place alone, until `expires_at`. Shown once.
    key: str
    expires_at: datetime


class GuestClaim(CamelModel):
    key: str = Field(min_length=20, max_length=128)


class ClaimedPlace(CamelModel):
    place_id: UUID


@guests.post("", status_code=201, responses=TOO_MANY)
def start_guest_scan(db: DbSession, settings: SettingsDep, response: Response) -> GuestScan:
    """An empty place for a visitor who has not signed up. No token. 404 while switched off."""
    response.headers["Cache-Control"] = "no-store"
    place, row, key = guest_scans.create(db, settings)
    consents.record_guest(db, settings, place.id, "web")
    db.commit()
    # The live room sleeps when idle: it starts while the visitor answers the camera prompt.
    live_wake.WAKER.nudge(settings)
    return GuestScan(place_id=place.id, key=key, expires_at=row.expires_at)


@guests.post("/claim", dependencies=operator)
def claim_guest_scan(
    value: GuestClaim,
    request: Request,
    db: DbSession,
    settings: SettingsDep,
    background: BackgroundTasks,
) -> ClaimedPlace:
    """Move a visitor's place, named by its key, to the account that signed in."""
    caller = caller_of(request)
    if caller.person_id:
        lock_member(db, caller)
    grant = place_keys.authenticate(db, value.key, organizations=settings.organizations)
    if guest_scans.LINK not in grant.scopes and guest_scans.VIEW not in grant.scopes:
        raise ForbiddenError("This key cannot claim a place.")
    place = scene(db, grant.scene_id, lock=True)
    guest_scans.claim(db, settings, place, creator(request), background)
    db.commit()
    return ClaimedPlace(place_id=place.id)
