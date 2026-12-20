"""One room per scan. Serialize changes against the scene head."""

from datetime import datetime, timedelta
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Body, HTTPException, Query
from livekit import api
from pydantic import AwareDatetime
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.api.deps import DbSession, RequireWriteOrPhoneKey, RequireWriteToken, SettingsDep
from app.models import Capture
from app.models.base import utcnow
from app.models.scene import Calibration, Element, Revision, Scene, SceneEvent, Sensor
from app.schemas import scene as s
from app.services.errors import ConflictError, InvalidInputError, NotFoundError
from app.services.scene_history import visible_elements, visible_events

router = APIRouter(prefix="/scenes", tags=["scenes"])
operator = [RequireWriteToken]


def scene(db: DbSession, scene_id: UUID, *, lock: bool = False) -> Scene:
    row = db.get(Scene, scene_id, with_for_update=lock)
    if row is None:
        raise NotFoundError("scene", scene_id)
    return row


def sensor(db: DbSession, scene_id: UUID, sensor_id: UUID, *, lock: bool = False) -> Sensor:
    row = db.get(Sensor, sensor_id, with_for_update=lock)
    if not row or row.retired or row.scene_id != scene_id:
        raise NotFoundError("sensor", sensor_id)
    return row


def calibration_read(row: Calibration) -> s.CalibrationRead:
    return s.CalibrationRead(**row.data, version=row.version, created_at=row.created_at)


def read(db: DbSession, row: Sensor) -> s.SensorRead:
    cal = (
        db.get(Calibration, (row.id, row.calibration_version)) if row.calibration_version else None
    )
    return s.SensorRead(
        id=row.id,
        kind=row.kind,
        name=row.name,
        simulated=row.simulated,
        calibration=calibration_read(cal) if cal else None,
    )


def save(db: DbSession) -> None:
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("Scan already registered") from exc


@router.post("", dependencies=operator, status_code=201)
def create_scene(value: s.SceneCreate, db: DbSession) -> s.SceneRead:
    if value.capture_id and not db.get(Capture, value.capture_id):
        raise NotFoundError("capture", value.capture_id)
    row = Scene(**value.model_dump())
    db.add(row)
    save(db)
    return s.SceneRead.model_validate(row)


@router.get("")
def scenes(
    db: DbSession, capture_id: Annotated[UUID | None, Query(alias="captureId")] = None
) -> list[s.SceneRead]:
    stmt = select(Scene).order_by(Scene.created_at.desc())
    if capture_id:
        stmt = stmt.where(Scene.capture_id == capture_id)
    return [s.SceneRead.model_validate(row) for row in db.scalars(stmt)]


@router.get("/{scene_id}")
def get_scene(scene_id: UUID, db: DbSession) -> s.SceneRead:
    return s.SceneRead.model_validate(scene(db, scene_id))


@router.post("/{scene_id}/sensors", dependencies=operator, status_code=201)
def create_sensor(scene_id: UUID, value: s.SensorCreate, db: DbSession) -> s.SensorRead:
    scene(db, scene_id)
    row = Sensor(scene_id=scene_id, **value.model_dump())
    db.add(row)
    db.commit()
    return read(db, row)


@router.get("/{scene_id}/sensors")
def sensors(scene_id: UUID, db: DbSession) -> list[s.SensorRead]:
    scene(db, scene_id)
    stmt = select(Sensor).where(Sensor.scene_id == scene_id, ~Sensor.retired).order_by(Sensor.name)
    return [read(db, row) for row in db.scalars(stmt)]


@router.get("/{scene_id}/sensors/{sensor_id}")
def get_sensor(scene_id: UUID, sensor_id: UUID, db: DbSession) -> s.SensorRead:
    return read(db, sensor(db, scene_id, sensor_id))


@router.put("/{scene_id}/sensors/{sensor_id}", dependencies=operator)
def update_sensor(
    scene_id: UUID, sensor_id: UUID, value: s.SensorCreate, db: DbSession
) -> s.SensorRead:
    row = sensor(db, scene_id, sensor_id, lock=True)
    row.name, row.kind, row.simulated = value.name, value.kind, value.simulated
    db.commit()
    return read(db, row)


@router.delete("/{scene_id}/sensors/{sensor_id}", dependencies=operator, status_code=204)
def retire(scene_id: UUID, sensor_id: UUID, db: DbSession) -> None:
    row = sensor(db, scene_id, sensor_id, lock=True)
    row.retired = True
    row.retired_at = utcnow()
    db.commit()


@router.put("/{scene_id}/sensors/{sensor_id}/calibration", dependencies=operator)
def calibrate(
    scene_id: UUID, sensor_id: UUID, value: s.CalibrationCreate, db: DbSession
) -> s.CalibrationRead:
    row = sensor(db, scene_id, sensor_id, lock=True)
    row.calibration_version += 1
    cal = Calibration(sensor_id=row.id, version=row.calibration_version, data=value.model_dump())
    db.add(cal)
    db.commit()
    return calibration_read(cal)


@router.get("/{scene_id}/sensors/{sensor_id}/calibration")
def calibrations(scene_id: UUID, sensor_id: UUID, db: DbSession) -> list[s.CalibrationRead]:
    sensor(db, scene_id, sensor_id)
    stmt = (
        select(Calibration).where(Calibration.sensor_id == sensor_id).order_by(Calibration.version)
    )
    return [calibration_read(c) for c in db.scalars(stmt)]


@router.get("/{scene_id}/elements")
def elements(
    scene_id: UUID,
    db: DbSession,
    at: AwareDatetime | None = None,
    as_believed_at: AwareDatetime | None = None,
) -> list[s.ElementRead]:
    scene(db, scene_id)
    return visible_elements(db, scene_id, at or utcnow(), as_believed_at or utcnow())


@router.get("/{scene_id}/events")
def events(
    scene_id: UUID,
    db: DbSession,
    at: AwareDatetime | None = None,
    as_believed_at: AwareDatetime | None = None,
) -> list[s.SceneEventRead]:
    scene(db, scene_id)
    return visible_events(db, scene_id, at, as_believed_at or utcnow())


@router.get("/{scene_id}/versions")
def versions(
    scene_id: UUID, db: DbSession, as_believed_at: AwareDatetime | None = None
) -> list[s.RevisionRead]:
    scene(db, scene_id)
    stmt = select(Revision).where(Revision.scene_id == scene_id).order_by(Revision.version)
    if as_believed_at:
        stmt = stmt.where(Revision.created_at <= as_believed_at)
    return [s.RevisionRead.model_validate(row) for row in db.scalars(stmt)]


def append(db: DbSession, head: Scene, value: s.RevisionCreate, now: datetime) -> Revision:
    scene_id = head.id
    head.version += 1
    effective = value.effective_at or now
    rev = Revision(
        scene_id=scene_id, version=head.version, created_at=now, op=value.op, effective_at=effective
    )
    if value.op in ("upsert", "remove"):
        key = value.element.id if value.op == "upsert" and value.element else value.id
        if not key or (value.op == "upsert" and not value.element):
            raise InvalidInputError("Missing element")
        rev.element_id = key
        if value.op == "upsert" and value.element:
            db.add(
                Element(
                    scene_id=scene_id,
                    id=key,
                    version=head.version,
                    created_at=effective,
                    data=value.element.model_dump(),
                )
            )
    elif value.op == "event":
        event = value.event
        if not event:
            raise InvalidInputError("Missing event")
        if event.sensor_id:
            sensor(db, scene_id, event.sensor_id)
        if event.revises:
            prior = db.get(SceneEvent, event.revises)
            if prior is None or prior.scene_id != scene_id or prior.time != event.time:
                raise InvalidInputError("Correction must reference the same scene and instant")
            if db.scalar(select(SceneEvent.id).where(SceneEvent.revises == event.revises)):
                raise ConflictError("Event already revised")
        rev.event_id = uuid4()
        rev.effective_at = event.time
        db.add(
            SceneEvent(
                id=rev.event_id, scene_id=scene_id, version=head.version, **event.model_dump()
            )
        )
    db.add(rev)
    return rev


@router.post("/{scene_id}/versions/batch", dependencies=operator)
def batch(
    scene_id: UUID,
    values: Annotated[list[s.RevisionCreate], Body(min_length=1, max_length=128)],
    db: DbSession,
) -> list[s.RevisionRead]:
    """Publish a rebuild, its event and any corrections at one belief instant."""
    with db.begin_nested():
        head = scene(db, scene_id, lock=True)
        now = utcnow()
        result = [s.RevisionRead.model_validate(append(db, head, value, now)) for value in values]
    db.commit()
    return result


@router.post("/{scene_id}/versions", dependencies=operator)
def revise(scene_id: UUID, value: s.RevisionCreate, db: DbSession) -> s.RevisionRead:
    return batch(scene_id, [value], db)[0]


@router.get("/{scene_id}/snapshot")
def snapshot(
    scene_id: UUID,
    db: DbSession,
    at: AwareDatetime | None = None,
    as_believed_at: AwareDatetime | None = None,
) -> s.Snapshot:
    head = scene(db, scene_id, lock=True)
    result = s.SceneRead.model_validate(head)
    known = as_believed_at or utcnow()
    instant = at or utcnow()
    if as_believed_at:
        result.version = (
            db.scalar(
                select(func.max(Revision.version)).where(
                    Revision.scene_id == scene_id, Revision.created_at <= known
                )
            )
            or 0
        )
    roster = []
    cutoff = min(known, instant)
    for row in db.scalars(
        select(Sensor)
        .where(
            Sensor.scene_id == scene_id,
            Sensor.registered_at <= cutoff,
            Sensor.retired_at.is_(None) | (Sensor.retired_at > cutoff),
        )
        .order_by(Sensor.name)
    ):
        cal = db.scalar(
            select(Calibration)
            .where(Calibration.sensor_id == row.id, Calibration.created_at <= cutoff)
            .order_by(Calibration.version.desc())
            .limit(1)
        )
        roster.append(
            s.SensorRead(
                id=row.id,
                name=row.name,
                kind=row.kind,
                simulated=row.simulated,
                calibration=calibration_read(cal) if cal else None,
            )
        )
    return s.Snapshot(
        scene=result,
        sensors=roster,
        elements=visible_elements(db, scene_id, instant, known),
        events=visible_events(db, scene_id, at, known),
    )


def mint(settings: SettingsDep, scene_id: UUID, role: str, participant: UUID) -> s.Grant:
    if not settings.livekit_url or not settings.livekit_api_key or not settings.livekit_api_secret:
        raise HTTPException(503, "Room unavailable")
    identity = f"{role}:{participant}"
    grants = api.VideoGrants(
        room_join=True,
        room=f"scene-{scene_id}",
        can_publish=role == "sensor",
        can_publish_sources=["camera"] if role == "sensor" else None,
        can_publish_data=True,
    )
    token = (
        api.AccessToken(settings.livekit_api_key, settings.livekit_api_secret)
        .with_identity(identity)
        .with_ttl(timedelta(minutes=10))
        .with_grants(grants)
        .to_jwt()
    )
    return s.Grant(url=settings.livekit_url, token=token, identity=identity, scene_id=scene_id)


@router.post("/{scene_id}/token", dependencies=operator)
def room_grant(
    scene_id: UUID, value: s.GrantRequest, db: DbSession, settings: SettingsDep
) -> s.Grant:
    scene(db, scene_id)
    participant = uuid4()
    if value.role == "sensor":
        if not value.sensor_id:
            raise InvalidInputError("Missing sensorId")
        participant = sensor(db, scene_id, value.sensor_id).id
    return mint(settings, scene_id, value.role, participant)


@router.post("/phone", dependencies=[RequireWriteOrPhoneKey], status_code=201)
def start_phone(value: s.PhoneScan, db: DbSession, settings: SettingsDep) -> s.Grant:
    # A phone may only publish as the new sensor it creates in a new room.
    scene_id, participant = uuid4(), uuid4()
    grant = mint(settings, scene_id, "sensor", participant)
    db.add(Scene(id=scene_id, name=value.name, scan_id=value.scan_id))
    db.add(Sensor(id=participant, scene_id=scene_id, name="iPhone", kind="phone", simulated=False))
    save(db)
    return grant
