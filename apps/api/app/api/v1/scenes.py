"""One room per scan. Serialize changes against the scene head."""

import base64
from datetime import timedelta
from typing import Annotated
from uuid import UUID, uuid4


from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request, Response
from livekit import api
from pydantic import AwareDatetime
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError

from app.api.deps import DbSession, RequireWriteOrPhoneKey, RequireWriteToken, SettingsDep
from app.models import Capture
from app.models.base import utcnow
from app.models.scene import Calibration, Element, Revision, Scene, SceneEvent, ScenePreview, Sensor
from app.schemas import scene as s
from app.services import scan_build
from app.services.errors import ConflictError, InvalidInputError, NotFoundError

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
    sensor(db, scene_id, sensor_id, lock=True).retired = True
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
def elements(scene_id: UUID, db: DbSession, at: AwareDatetime | None = None) -> list[s.ElementRead]:
    scene(db, scene_id)
    t = at or utcnow()
    stmt = (
        select(Element)
        .where(
            Element.scene_id == scene_id,
            Element.created_at <= t,
            or_(Element.superseded_at.is_(None), Element.superseded_at > t),
        )
        .order_by(Element.id)
    )
    return [
        s.ElementRead(
            **e.data, version=e.version, created_at=e.created_at, superseded_at=e.superseded_at
        )
        for e in db.scalars(stmt)
    ]


@router.get("/{scene_id}/events")
def events(
    scene_id: UUID, db: DbSession, at: AwareDatetime | None = None
) -> list[s.SceneEventRead]:
    scene(db, scene_id)
    stmt = select(SceneEvent).where(SceneEvent.scene_id == scene_id).order_by(SceneEvent.time)
    if at:
        stmt = stmt.where(SceneEvent.time <= at)
    return [s.SceneEventRead.model_validate(e) for e in db.scalars(stmt)]


@router.get("/{scene_id}/versions")
def versions(scene_id: UUID, db: DbSession) -> list[s.RevisionRead]:
    scene(db, scene_id)
    stmt = select(Revision).where(Revision.scene_id == scene_id).order_by(Revision.version)
    return [s.RevisionRead.model_validate(row) for row in db.scalars(stmt)]


@router.post("/{scene_id}/versions", dependencies=operator)
def revise(scene_id: UUID, value: s.RevisionCreate, db: DbSession) -> s.RevisionRead:
    content = None
    if value.preview_base64 is not None:
        if value.op != "upsert" or value.expected_version is None:
            raise InvalidInputError("Preview requires a conditional upsert")
        try:
            content = base64.b64decode(value.preview_base64, validate=True)
        except ValueError as exc:
            raise InvalidInputError("Invalid preview encoding") from exc
    head = scene(db, scene_id, lock=True)
    rev = Revision(scene_id=scene_id, version=head.version + 1, created_at=utcnow(), op=value.op)
    if value.op in ("upsert", "remove"):
        key = value.element.id if value.op == "upsert" and value.element else value.id
        if not key or (value.op == "upsert" and not value.element):
            raise InvalidInputError("Missing element")
        rev.element_id = key
        previous = db.scalar(
            select(Element).where(
                Element.scene_id == scene_id, Element.id == key, Element.superseded_at.is_(None)
            )
        )
        if value.expected_version is not None and value.expected_version != (
            previous.version if previous else 0
        ):
            raise ConflictError("Element changed since preview was built")
        if previous:
            previous.superseded_at = rev.created_at
        if value.op == "upsert" and value.element:
            db.add(
                Element(
                    scene_id=scene_id,
                    id=key,
                    version=rev.version,
                    created_at=rev.created_at,
                    data=value.element.model_dump(),
                )
            )
    elif value.op == "event":
        if not value.event:
            raise InvalidInputError("Missing event")
        if value.event.sensor_id:
            sensor(db, scene_id, value.event.sensor_id)
        db.add(SceneEvent(scene_id=scene_id, version=rev.version, **value.event.model_dump()))
    head.version = rev.version
    if content is not None:
        db.add(ScenePreview(scene_id=scene_id, version=rev.version, content=content))
    db.add(rev)
    db.commit()
    return s.RevisionRead.model_validate(rev)


@router.get("/{scene_id}/snapshot")
def snapshot(scene_id: UUID, db: DbSession) -> s.Snapshot:
    head = scene(db, scene_id, lock=True)
    return s.Snapshot(
        scene=s.SceneRead.model_validate(head),
        sensors=sensors(scene_id, db),
        elements=elements(scene_id, db),
        events=events(scene_id, db),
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
def start_phone(
    value: s.PhoneScan, request: Request, db: DbSession, settings: SettingsDep
) -> s.Grant:
    # A phone may only publish as the new sensor it creates in a new room.
    scene_id, participant = uuid4(), uuid4()
    grant = mint(settings, scene_id, "sensor", participant)
    db.add(
        Scene(
            id=scene_id,
            name=value.name,
            scan_id=value.scan_id,
            phone_owned=request.state.api_credential == "phone",
        )
    )
    db.add(Sensor(id=participant, scene_id=scene_id, name="iPhone", kind="phone", simulated=False))
    save(db)
    return grant


@router.get(
    "/{scene_id}/previews/{version}",
    dependencies=operator,
    response_class=Response,
    responses={200: {"content": {"application/octet-stream": {}}}},
)
def preview(scene_id: UUID, version: int, db: DbSession) -> Response:
    row = db.get(ScenePreview, (scene_id, version))
    if row is None:
        raise NotFoundError("scene preview", version)
    return Response(
        row.content,
        media_type="application/octet-stream",
        headers={
            "Cache-Control": "private, max-age=3600, immutable",
            "X-Content-Type-Options": "nosniff",
        },
    )

@router.post("/phone/{scan_id}/stop", dependencies=[RequireWriteOrPhoneKey])
def stop_scan(scan_id: UUID, request: Request, db: DbSession) -> s.SceneRead:
    head = db.scalar(select(Scene).where(Scene.scan_id == scan_id).with_for_update())
    if head is None:
        raise NotFoundError("scan", scan_id)
    scan_build.authorize(head, phone=request.state.api_credential == "phone")
    if not head.stopped_at:
        head.stopped_at = utcnow()
        db.commit()
    return s.SceneRead.model_validate(head)


@router.post("/{scene_id}/build", dependencies=[RequireWriteOrPhoneKey])
def build_scan(
    scene_id: UUID, value: s.ScanBuild, request: Request, db: DbSession, background: BackgroundTasks
) -> s.SceneRead:
    head = scene(db, scene_id, lock=True)
    scan_build.authorize(head, phone=request.state.api_credential == "phone")
    if not head.stopped_at:
        raise ConflictError("Scan still recording")
    if head.quality and head.quality != value.quality:
        raise ConflictError("Quality already selected")
    head.quality = value.quality
    head.keep_improving = value.keep_improving
    scan_build.dispatch(db, head, background)
    db.commit()
    return s.SceneRead.model_validate(head)
