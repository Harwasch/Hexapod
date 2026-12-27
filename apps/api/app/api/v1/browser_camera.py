"""A browser's own camera joins a place as a live sensor, with no app.

One browser is one sensor in a place: the page keeps a random device id and sends it
on every join, and only its digest (scoped to the place) is stored. The answer is a
sensor room grant, the same kind a phone gets, so the room, the live builder and the
viewers treat the browser like any other sensor (docs/live-protocol.md, browser camera).

Owner only for now. A one-place camera key (scope `sensor:publish`) from the sign-in
work will be accepted here too, so a phone can join from a QR on the owner's laptop.
"""

import hashlib
from uuid import UUID

from fastapi import APIRouter, Response
from pydantic import Field
from sqlalchemy import select

from app.api.deps import DbSession, SettingsDep
from app.api.v1.scenes import deleted_sensors, mint, operator, scene
from app.models.scene import Sensor
from app.schemas.base import CamelModel
from app.schemas.scene import Grant
from app.services import live_wake
from app.services.errors import NotFoundError

router = APIRouter(tags=["places"])
KIND = "browser"


class BrowserCameraJoin(CamelModel):
    # crypto.randomUUID() or 22+ url-safe characters, kept in the browser's storage.
    device: str = Field(min_length=16, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    name: str = Field(default="Browser camera", min_length=1, max_length=80)


class BrowserCamera(CamelModel):
    sensor_id: UUID
    grant: Grant


def device_digest(scene_id: UUID, device: str) -> str:
    # Scoped to the place, so one browser's id links nothing across places.
    return hashlib.sha256(f"{scene_id}:{device}".encode()).hexdigest()


@router.post("/places/{scene_id}/browser-camera", dependencies=operator, status_code=201)
def join_browser_camera(
    scene_id: UUID,
    value: BrowserCameraJoin,
    db: DbSession,
    settings: SettingsDep,
    response: Response,
) -> BrowserCamera:
    if not settings.browser_camera_enabled:
        raise NotFoundError("browser camera", scene_id)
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
    return BrowserCamera(sensor_id=sensor_id, grant=grant)
