"""One room per place. Serialize changes against the scene head."""

import asyncio
import base64
import hmac
import logging
import re
import struct
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from time import monotonic
from typing import Annotated, Any
from uuid import UUID, uuid4

import aiohttp
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Body,
    Depends,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
)
from livekit import api
from pydantic import AwareDatetime
from sqlalchemy import Select, String, cast, func, select, text, tuple_
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session, defer, sessionmaker

from app.api import gate
from app.api.deps import DbSession, RequireWriteOrPhoneKey, SettingsDep, require_scene_operator
from app.api.scene_access import RequireBuild, Scope, Viewer, viewer
from app.config import Settings
from app.models import Capture
from app.models.account import FOUNDER_ACCOUNT_ID
from app.models.base import utcnow
from app.models.draw import DrawView
from app.models.scene import (
    Calibration,
    Element,
    PlacementAttempts,
    Revision,
    Scene,
    SceneEvent,
    ScenePreview,
    SceneScan,
    Sensor,
)
from app.schemas import scene as s
from app.services import (
    activity,
    alerts,
    audit,
    blob_store,
    browser_pairing,
    browser_scan,
    draw,
    held_split,
    keyframes,
    live_builders,
    live_wake,
    place_graph,
    place_lod,
    place_retention,
    presence,
    scan_build,
    scan_improve,
    scan_progress,
)
from app.services.errors import (
    ConflictError,
    ForbiddenError,
    InvalidInputError,
    NotFoundError,
    UnauthorizedError,
)
from app.services.phone_device import check_scan, device_id
from app.services.scene_history import (
    MODEL_PREFIX,
    agent_layer,
    deleted_scans,
    deleted_sensors,
    element_history,
    hidden_publishers,
    publisher,
    visible_elements,
    visible_events,
    visible_revision,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/scenes", tags=["scenes"])
operator = [Depends(require_scene_operator)]


def snapshot_reader(db: DbSession) -> Iterator[Session]:
    # Keep all queries on one PostgreSQL snapshot, even when an observation
    # commits between the head, roster and history reads.
    with Session(db.get_bind(), info={"audit": db.info.get("audit")}) as reader:
        if scope := db.info.get("tenant_scope"):
            from app.services.tenant_scope import bind

            bind(reader, *scope, snapshot=True)
        else:
            # Psycopg includes both properties in BEGIN on this fresh connection.
            reader.connection(
                execution_options={
                    "isolation_level": "REPEATABLE READ",
                    "postgresql_readonly": True,
                }
            )
        yield reader


SnapshotReader = Annotated[Session, Depends(snapshot_reader)]


def scene(db: DbSession, scene_id: UUID, *, lock: bool = False, deleted: bool = False) -> Scene:
    # populate_existing: a row already in the session keeps stale columns otherwise,
    # so a locked head would hand out a version another writer already took.
    row = db.get(Scene, scene_id, with_for_update=lock, populate_existing=lock)
    # A soft-deleted place is hidden from every route except restore.
    if row is None or (row.deleted_at is not None and not deleted):
        raise NotFoundError("scene", scene_id)
    return row


def sensor(db: DbSession, scene_id: UUID, sensor_id: UUID, *, lock: bool = False) -> Sensor:
    scene(db, scene_id)
    stmt = select(Sensor).where(
        Sensor.id == sensor_id, Sensor.id.not_in(deleted_sensors(db, scene_id))
    )
    row = db.scalar(stmt.with_for_update() if lock else stmt)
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
        bridge=row.bridge_slot is not None,
        device_id=device_id(row.scene_id, row.device_hash) if row.device_hash else None,
        calibration=calibration_read(cal) if cal else None,
    )


def save(db: DbSession) -> None:
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("Scan already registered") from exc


def lock_scan(db: Session, key: UUID) -> None:
    # Same order as bundle admission. Serialize retries before the rolling budget lock.
    stmt = text("SELECT pg_advisory_xact_lock(:key)")
    params = {"key": int.from_bytes(key.bytes[:8], "big", signed=True)}
    # Only the first statement of a transaction may be retried. A rollback
    # after earlier work (a sweep's previous merge) would silently drop it.
    first = not db.in_transaction()
    try:
        db.execute(stmt, params)
    except DBAPIError as exc:
        # Pre-ping handles stale checkouts. A disconnect between checkout and
        # this first statement is also safe to retry. Never replay writes.
        if not exc.connection_invalidated or not first:
            raise
        db.rollback()
        db.execute(stmt, params)


REGISTERED = ("new", "matched", "confirmed", "moved")


def founding(db: Session, place: UUID, scan: UUID) -> bool:
    """No other live visit of `place` has a frame yet, so this one may set it."""
    other = select(SceneScan.id).where(
        SceneScan.scene_id == place,
        SceneScan.id != scan,
        SceneScan.deleted_at.is_(None),
        SceneScan.result.in_(REGISTERED),
    )
    return db.scalar(other.limit(1)) is None


def latest(db: Session, scene_id: UUID) -> SceneScan | None:
    stmt = select(SceneScan).where(SceneScan.scene_id == scene_id, SceneScan.deleted_at.is_(None))
    return db.scalar(stmt.order_by(SceneScan.started_at.desc(), SceneScan.id.desc()).limit(1))


def describe(db: Session, row: Scene, scan: SceneScan | None = None) -> s.SceneRead:
    return describe_many(db, [row], scan)[0]


def describe_many(
    db: Session, rows: Sequence[Scene], scan: SceneScan | None = None
) -> list[s.SceneRead]:
    """`describe` for many places in a fixed number of statements: the head revision's
    time, the visit count, the newest visit and its pending upgrade, each read once for
    all of them. `scan`, when given, stands in for every place's newest visit."""
    if not rows:
        return []
    ids = [row.id for row in rows]
    heads = [(row.id, row.version) for row in rows if row.version]
    revised: dict[UUID, datetime] = {}
    if heads:
        revised = {
            key: created
            for key, created in db.execute(
                select(Revision.scene_id, Revision.created_at).where(
                    tuple_(Revision.scene_id, Revision.version).in_(heads)
                )
            ).tuples()
        }
    counts = dict(
        db.execute(
            select(SceneScan.scene_id, func.count())
            .where(SceneScan.scene_id.in_(ids), SceneScan.deleted_at.is_(None))
            .group_by(SceneScan.scene_id)
        )
        .tuples()
        .all()
    )
    newest: dict[UUID, SceneScan] = {}
    if scan is not None:
        newest = {key: scan for key in ids}
    else:
        newest = {
            item.scene_id: item
            for item in db.scalars(
                select(SceneScan)
                .where(SceneScan.scene_id.in_(ids), SceneScan.deleted_at.is_(None))
                .distinct(SceneScan.scene_id)
                .order_by(SceneScan.scene_id, SceneScan.started_at.desc(), SceneScan.id.desc())
            )
        }
    upgrades = scan_build.pending_many(db, list(newest.values()))
    results = []
    for row in rows:
        result = s.SceneRead.model_validate(row)
        result.updated_at = revised.get(row.id, row.created_at) if row.version else row.created_at
        result.visit_count = counts.get(row.id, 0)
        if latest_scan := newest.get(row.id):
            result.updated_at = max(
                result.updated_at,
                latest_scan.started_at,
                latest_scan.stopped_at or latest_scan.started_at,
            )
            result.scan_id = None if latest_scan.anonymous else latest_scan.id
            result.capture_id = latest_scan.capture_id
            result.stopped_at = latest_scan.stopped_at
            result.quality = latest_scan.quality
            result.build_job_id = latest_scan.build_job_id
            result.upgrade_quality = upgrades.get(latest_scan.id)
        results.append(result)
    return results


@router.post("", dependencies=operator, status_code=201)
def create_scene(value: s.SceneCreate, db: DbSession) -> s.SceneRead:
    if value.capture_id and not db.get(Capture, value.capture_id):
        raise NotFoundError("capture", value.capture_id)
    row = Scene(name=value.name, id=uuid4())
    if value.scan_id or value.capture_id:
        db.add(
            SceneScan(
                id=value.scan_id or uuid4(),
                anonymous=value.scan_id is None,
                scene_id=row.id,
                capture_id=value.capture_id,
            )
        )
    db.add(row)
    save(db)
    return describe(db, row)


def owned(stmt: Select[Any], request: Request, db: Session) -> Select[Any]:
    """Only the caller's own places, plus any a customer let us into (gate.SupportGrant)."""
    owners, granted = gate.visible_owners(request, db)
    return stmt.where(Scene.owner_id.in_(owners) | Scene.id.in_(granted))


@router.get("")
def scenes(
    request: Request,
    db: DbSession,
    device: Scope,
    capture_id: Annotated[UUID | None, Query(alias="captureId")] = None,
    deleted: bool = False,
) -> list[s.SceneRead]:
    if deleted and gate.caller_of(request).role == "viewer":
        raise ForbiddenError("Insufficient role.")
    if deleted and device:
        return []
    if deleted:
        # The restore list: soft-deleted places not yet purged, newest first.
        trash = owned(select(Scene).where(Scene.deleted_at.is_not(None)), request, db)
        rows = []
        for row in db.scalars(trash.order_by(Scene.deleted_at.desc())):
            item = s.SceneRead.model_validate(row)
            if row.deleted_at:
                item.restore_until = row.deleted_at + place_retention.RETENTION
            rows.append(item)
        return rows
    stmt = owned(
        select(Scene).where(Scene.deleted_at.is_(None)).order_by(Scene.created_at.desc()),
        request,
        db,
    )
    if device:
        stmt = stmt.where(Scene.id.in_(browser_pairing.places(device)))
    if capture_id:
        stmt = stmt.join(SceneScan).where(
            SceneScan.capture_id == capture_id, SceneScan.deleted_at.is_(None)
        )
    # Resolve tombstones before checking for elements or choosing a cover.
    # Do not load preview blobs here.
    heads = (
        select(Revision.scene_id, Revision.version, Revision.op)
        .distinct(Revision.scene_id, Revision.element_id)
        .order_by(
            Revision.scene_id,
            Revision.element_id,
            Revision.effective_at.desc(),
            Revision.version.desc(),
        )
    )
    # A phone may disappear before matching. Keep its room resumable by ID
    # and leave operator-created rooms with no scans visible.
    provisional = (
        select(SceneScan.scene_id)
        .group_by(SceneScan.scene_id)
        .having(
            func.bool_and(
                (SceneScan.result == "pending") & (SceneScan.method != browser_scan.UPLOADING)
            )
        )
    )
    elements = (
        heads.where(
            Revision.scene_id == Scene.id,
            Revision.element_id.is_not(None),
            Revision.effective_at <= utcnow(),
        )
        .correlate(Scene)
        .subquery()
    )
    has_elements = select(1).where(elements.c.op == "upsert").exists()
    stmt = stmt.where(Scene.id.not_in(provisional) | has_elements)
    # Joined on the element id as well as the version (one element per version, so the
    # same rows): on version alone the planner, misjudging the keyframe filter as a
    # handful of rows, merge-joined every keyframe of a place against every other --
    # 4.9 M comparisons and 286 ms for 5,400 keyframes, growing with the square of a
    # place's history. With the id it is one ordered pass (25 ms).
    current = (
        heads.add_columns(Revision.element_id).where(Revision.element_id.like("kf:%")).subquery()
    )
    covers = dict(
        db.execute(
            select(Element.scene_id, func.max(Element.version))
            .join(
                current,
                (Element.scene_id == current.c.scene_id)
                & (Element.id == current.c.element_id)
                & (Element.version == current.c.version),
            )
            .where(
                Element.data["class_name"].as_string() == "keyframe",
                func.split_part(Element.id, ":", 2).not_in(
                    select(cast(SceneScan.sensor_id, String)).where(
                        SceneScan.sensor_id.is_not(None),
                        SceneScan.result == "unregistered",
                    )
                ),
                func.split_part(Element.id, ":", 2).not_in(
                    select(cast(deleted_sensors(db).subquery().c[0], String))
                ),
            )
            .group_by(Element.scene_id)
        )
        .tuples()
        .all()
    )
    counts = dict(
        db.execute(
            select(SceneScan.scene_id, func.count())
            .where(SceneScan.deleted_at.is_(None))
            .group_by(SceneScan.scene_id)
        )
        .tuples()
        .all()
    )
    aliases = dict(
        db.execute(
            select(SceneEvent.scene_id, SceneEvent.payload["mergedInto"].as_string())
            .where(SceneEvent.kind == "departed", SceneEvent.payload.has_key("mergedInto"))
            .distinct(SceneEvent.scene_id)
            .order_by(SceneEvent.scene_id, SceneEvent.version.desc())
        )
        .tuples()
        .all()
    )
    selected = (
        db.scalar(select(SceneScan).where(SceneScan.capture_id == capture_id))
        if capture_id
        else None
    )
    places = list(db.scalars(stmt))
    rows = []
    for row, item in zip(places, describe_many(db, places, selected), strict=True):
        item.thumbnail_version = covers.get(row.id)
        item.visit_count = counts.get(row.id, 0)
        if not device and not item.visit_count and row.id in aliases:
            item.merged_into = UUID(aliases[row.id])
        rows.append(item)
    return rows


#: Every page and live service asks who is in the rooms, and each answer costs new
#: connections to the room server. Whoever asks within this many seconds shares one.
ROOMS_S = 1.5


class RoomReads:
    def __init__(self) -> None:
        self.last: tuple[Settings, float, asyncio.Task[list[tuple[UUID, UUID]]]] | None = None

    def recent(self, scene_id: UUID) -> set[UUID]:
        """Reuse completed discovery for opening snapshots. Never start or wait on a read."""
        last = self.last
        if not last or monotonic() - last[1] >= ROOMS_S:
            return set()
        task = last[2]
        if not task.done() or task.cancelled() or task.exception():
            return set()
        return {sensor for place, sensor in task.result() if place == scene_id}

    async def __call__(self, settings: SettingsDep) -> list[tuple[UUID, UUID]]:
        """Only sensor presence counts. Workers and viewers must never sustain a room."""
        now = monotonic()
        if self.last is None or self.last[0] is not settings or now - self.last[1] >= ROOMS_S:
            self.last = (settings, now, asyncio.create_task(read_rooms(settings)))
        # One caller going away must not cancel the read for the others.
        return await asyncio.shield(self.last[2])


async def read_rooms(settings: Settings) -> list[tuple[UUID, UUID]]:
    if not settings.livekit_url or not settings.livekit_api_key or not settings.livekit_api_secret:
        raise HTTPException(503, "Room unavailable")
    # An idle-stopped room has no sensors. Asking it would start it (live_wake).
    if await asyncio.to_thread(live_wake.WAKER.room_stopped, settings):
        return []
    present = []
    try:
        async with (
            asyncio.timeout(6),
            api.LiveKitAPI(
                settings.livekit_url, settings.livekit_api_key, settings.livekit_api_secret
            ) as client,
        ):
            rooms = await client.room.list_rooms(api.ListRoomsRequest())
            for room in rooms.rooms:
                if not room.name.startswith("scene-"):
                    continue
                try:
                    scene_id = UUID(room.name[6:])
                except ValueError:
                    continue
                roster = await client.room.list_participants(
                    api.ListParticipantsRequest(room=room.name)
                )
                for participant in roster.participants:
                    if participant.identity.startswith("sensor:"):
                        try:
                            present.append((scene_id, UUID(participant.identity[7:])))
                        except ValueError:
                            continue
    except (TimeoutError, aiohttp.ClientError, api.TwirpError):
        raise HTTPException(503, "Room discovery unavailable") from None
    return present


room_sensors = RoomReads()


@router.get("/starts")
def scan_starts(
    request: Request, device: Scope, db: DbSession, response: Response
) -> list[tuple[UUID, UUID]]:
    """Short overlapping window for visible lists. No room RPC or snapshot reads."""
    response.headers["Cache-Control"] = "no-store"
    stmt = (
        select(SceneScan.scene_id, SceneScan.id)
        .join(Scene, Scene.id == SceneScan.scene_id)
        .join(Sensor, Sensor.id == SceneScan.sensor_id)
        .where(
            Scene.deleted_at.is_(None),
            SceneScan.deleted_at.is_(None),
            SceneScan.stopped_at.is_(None),
            SceneScan.started_at >= utcnow() - timedelta(seconds=8),
            (SceneScan.result != "pending") | SceneScan.joined,
            Sensor.scene_id == Scene.id,
            Sensor.kind == "phone",
            ~Sensor.retired,
        )
        .order_by(SceneScan.started_at.desc(), SceneScan.id.desc())
        .limit(16)
    )
    stmt = owned(stmt, request, db)
    if device:
        stmt = stmt.where(Scene.id.in_(browser_pairing.places(device)))
    return [(place, scan) for place, scan in db.execute(stmt)]


@dataclass(frozen=True)
class LiveBuilder:
    name: str
    slots: int
    held: frozenset[UUID]


def live_builder(
    request: Request, settings: SettingsDep, credentials: Viewer
) -> LiveBuilder | None:
    """The scene services machine polling, if it is one (tools/live/supervisor).

    Read from the raw headers, not declared: this is between two of our own services, not
    part of the public contract. Only the write token, or the live services' own key once
    the sign-in gate has checked it (`caller.service`), may take scans. From anyone else
    the headers mean nothing.
    """
    name = request.headers.get("x-live-builder")
    if name is None or credentials is None or not settings.api_write_token:
        return None
    if getattr(
        getattr(request.state, "caller", None), "service", None
    ) != "live" and not hmac.compare_digest(
        credentials.credentials.encode(), settings.api_write_token.encode()
    ):
        return None
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name):
        raise InvalidInputError("Invalid builder")
    try:
        slots = int(request.headers.get("x-live-builder-slots", "1"))
        held = request.headers.get("x-live-builder-scenes", "")
        return LiveBuilder(name, slots, frozenset(UUID(i) for i in held.split(",") if i))
    except ValueError:
        raise InvalidInputError("Invalid builder") from None


@router.get("/active")
def active_scenes(
    request: Request,
    device: Scope,
    db: DbSession,
    present: Annotated[list[tuple[UUID, UUID]], Depends(room_sensors)],
    response: Response,
    settings: SettingsDep,
    builder: Annotated[LiveBuilder | None, Depends(live_builder)],
) -> list[UUID]:
    draws = settings.draw_view == "owner" and gate.caller_of(request).service == "live"
    if not present and not draws:
        return assigned(builder, [], response, settings)
    if present:
        presence.CAMERAS.saw(db, [sensor for _, sensor in present])
    # stopped_at ends recording only. A parked phone or fixed camera may still observe.
    candidates = select(Sensor.scene_id).join(Scene, Scene.id == Sensor.scene_id)
    if settings.tenant_rls or settings.rights:
        candidates = candidates.where(Sensor.id.not_in(deleted_sensors(db)))
    else:
        candidates = candidates.outerjoin(SceneScan, SceneScan.sensor_id == Sensor.id).where(
            SceneScan.deleted_at.is_(None)
        )
    stmt = (
        candidates.where(
            Scene.deleted_at.is_(None),
            ~Sensor.retired,
            tuple_(Sensor.scene_id, Sensor.id).in_(present),
        )
        .group_by(Sensor.scene_id)
        .order_by(func.min(Sensor.registered_at), Sensor.scene_id)
    )
    stmt = owned(stmt, request, db)
    if device:
        stmt = stmt.where(Scene.id.in_(browser_pairing.places(device)))
    rooms = list(db.scalars(stmt)) if present else []
    if not draws:
        return assigned(builder, rooms, response, settings)
    # Only the room service needs these flags. A queued scan-only draw has no presence.
    pending = list(
        db.scalars(
            select(DrawView.scene_id)
            .join(Scene)
            .where(
                Scene.owner_id == FOUNDER_ACCOUNT_ID,
                Scene.deleted_at.is_(None),
                DrawView.status.in_(("queued", "collecting", "drawing")),
                DrawView.deadline > utcnow(),
            )
            .distinct()
            .order_by(DrawView.scene_id)
        )
    )
    if settings.rights:
        # Cleanup runs independently of presence, lease age and job status.
        pending.extend(
            db.scalars(
                select(DrawView.scene_id)
                .join(Scene)
                .where(
                    Scene.owner_id == FOUNDER_ACCOUNT_ID,
                    DrawView.request["atlas_cleanup"].is_not(None),
                )
                .distinct()
                .order_by(DrawView.scene_id)
            )
        )
    mine = assigned(builder, list(dict.fromkeys([*rooms, *pending])), response, settings)
    enabled = set(pending)
    if draw.models(settings):
        enabled.update(
            db.scalars(
                select(Scene.id).where(Scene.id.in_(mine), Scene.owner_id == FOUNDER_ACCOUNT_ID)
            )
        )
    response.headers["X-Live-Draw"] = ",".join(str(i) for i in mine if i in enabled)
    response.headers["X-Live-Draw-Only"] = ",".join(str(i) for i in mine if i not in rooms)
    return mine


def assigned(
    builder: LiveBuilder | None, active: list[UUID], response: Response, settings: Settings
) -> list[UUID]:
    """What this caller is told: a builder only its own scans, anyone else all of them."""
    keep_warm = True
    if builder:
        # One builder per scan (live_builders). The echo tells it so; without it a pool
        # would all build the same scans.
        response.headers["X-Live-Builder"] = builder.name
        mine = live_builders.BUILDERS.assign(builder.name, builder.slots, builder.held, active)
        if mine.short:
            live_wake.WAKER.nudge(settings)
        active, keep_warm = mine.scenes, mine.spare
    # The supervisor stays up for its idle window after the last wake (live_wake).
    age = live_wake.WAKER.wanted_age()
    if age is not None and keep_warm:
        response.headers["X-Live-Wanted-Age"] = str(int(age))
    return active


@router.delete("/{scene_id}", dependencies=operator, status_code=204)
def delete_scene(scene_id: UUID, db: DbSession) -> None:
    # Soft delete with its visits, recoverable for seven days (place_retention).
    # A linked capture and its bucket objects have a separate owner/lifetime.
    place_retention.delete_place(db, scene(db, scene_id, lock=True))
    db.commit()


@router.get("/{scene_id}", dependencies=viewer)
def get_scene(scene_id: UUID, db: DbSession) -> s.SceneRead:
    return describe(db, scene(db, scene_id))


@router.post("/{scene_id}/sensors", dependencies=operator, status_code=201)
def create_sensor(scene_id: UUID, value: s.SensorCreate, db: DbSession) -> s.SensorRead:
    scene(db, scene_id, lock=True)
    row = Sensor(scene_id=scene_id, **value.model_dump())
    db.add(row)
    db.flush()
    if value.kind == "phone" and (scan := latest(db, scene_id)) and scan.sensor_id is None:
        scan.sensor_id = row.id
    db.commit()
    return read(db, row)


def people_allowed(settings: Settings, place: Scene) -> bool:
    # Support access is not ownership. Never send owner identifiers to cameras.
    return place.owner_id is not None and (
        settings.live_people == "on"
        or (settings.live_people == "owner" and place.owner_id == FOUNDER_ACCOUNT_ID)
    )


@router.get("/{scene_id}/sensors", dependencies=viewer)
def sensors(
    scene_id: UUID, db: DbSession, settings: SettingsDep, response: Response
) -> list[s.SensorRead]:
    place = scene(db, scene_id)
    response.headers["X-Live-People"] = "on" if people_allowed(settings, place) else "off"
    response.headers["X-Live-Alerts"] = "on" if alerts.watching(db, settings, place) else "off"
    response.headers["Cache-Control"] = "no-store"
    stmt = (
        select(Sensor)
        .where(
            Sensor.scene_id == scene_id,
            ~Sensor.retired,
            Sensor.id.not_in(deleted_sensors(db, scene_id)),
        )
        .order_by(Sensor.name)
    )
    return [read(db, row) for row in db.scalars(stmt)]


@router.get("/{scene_id}/sensors/{sensor_id}", dependencies=viewer)
def get_sensor(scene_id: UUID, sensor_id: UUID, db: DbSession) -> s.SensorRead:
    return read(db, sensor(db, scene_id, sensor_id))


@router.put("/{scene_id}/sensors/{sensor_id}", dependencies=operator)
def update_sensor(
    scene_id: UUID, sensor_id: UUID, value: s.SensorCreate, db: DbSession
) -> s.SensorRead:
    row = sensor(db, scene_id, sensor_id, lock=True)
    if row.bridge_slot is not None:
        raise ConflictError("Managed by Tapo bridge")
    row.name, row.kind, row.simulated = value.name, value.kind, value.simulated
    db.commit()
    return read(db, row)


@router.delete("/{scene_id}/sensors/{sensor_id}", dependencies=operator, status_code=204)
def retire(scene_id: UUID, sensor_id: UUID, db: DbSession) -> None:
    row = sensor(db, scene_id, sensor_id, lock=True)
    if row.bridge_slot is not None:
        raise ConflictError("Managed by Tapo bridge")
    row.retired = True
    row.retired_at = utcnow()
    db.commit()


@router.put("/{scene_id}/sensors/{sensor_id}/calibration", dependencies=operator)
def calibrate(
    request: Request,
    scene_id: UUID,
    sensor_id: UUID,
    value: s.CalibrationCreate,
    db: DbSession,
    expected_version: Annotated[int | None, Query(alias="expectedVersion", ge=0)] = None,
) -> s.CalibrationRead:
    row = sensor(db, scene_id, sensor_id, lock=True)
    if gate.caller_of(request).kind == "service" and value.method == "manual":
        raise ForbiddenError("Only the place owner can save a manual pose.")
    if expected_version is not None and row.calibration_version != expected_version:
        raise ConflictError("Calibration changed")
    released = False
    data = value.model_dump()
    if row.calibration_version and value.method != "manual":
        prior = db.get(Calibration, (row.id, row.calibration_version))
        # The owner can hand a camera back to the automatic search. The hand
        # placement stays in the history. A worker can never ask for this.
        released = (
            gate.caller_of(request).kind != "service"
            and expected_version is not None
            and value.method == "T2/retry"
            and value.registration == "lost"
        )
        if prior and prior.data.get("method") == "manual" and not released:
            # Manual saves have no solve score. Only a movement observation
            # against this exact version can invalidate the placement.
            if not (
                expected_version is not None
                and value.method == "T2/moving"
                and value.registration == "drift"
                and prior.data.get("registration") == "registered"
            ):
                return calibration_read(prior)
            data = dict(prior.data, registration="drift", reason="Camera moved")
    row.calibration_version += 1
    cal = Calibration(sensor_id=row.id, version=row.calibration_version, data=data)
    db.add(cal)
    if released and audit.enabled(db):
        audit.record(db, scene(db, scene_id).owner_id, "camera.released", row.id)
    db.commit()
    return calibration_read(cal)


@router.post("/{scene_id}/sensors/{sensor_id}/placement-attempts", dependencies=operator)
def record_attempt(
    request: Request, scene_id: UUID, sensor_id: UUID, value: s.PlacementAttempt, db: DbSession
) -> bool:
    caller = gate.caller_of(request)
    if caller.kind != "operator" and not (caller.kind == "service" and caller.service == "live"):
        raise ForbiddenError("Worker only")
    # Serialize concurrent writers, including the first insert. Never bump calibration.
    sensor(db, scene_id, sensor_id, lock=True)
    row = db.get(PlacementAttempts, sensor_id)
    if row is None:
        row = PlacementAttempts(sensor_id=sensor_id, attempts=[])
        db.add(row)
    row.attempts = [*row.attempts[-3:], value.model_dump()]
    db.commit()
    return True


@router.get("/{scene_id}/sensors/{sensor_id}/placement-attempts", dependencies=operator)
def placement_attempts(
    request: Request, scene_id: UUID, sensor_id: UUID, db: DbSession, response: Response
) -> list[s.PlacementAttempt]:
    # Also deny anonymous requests on development servers with the token unset.
    if gate.caller_of(request).kind not in ("operator", "customer"):
        raise ForbiddenError("Owner only")
    sensor(db, scene_id, sensor_id)
    response.headers["Cache-Control"] = "private, no-store"
    row = db.get(PlacementAttempts, sensor_id)
    return [s.PlacementAttempt.model_validate(v) for v in row.attempts] if row else []


@router.get("/{scene_id}/sensors/{sensor_id}/calibration", dependencies=viewer)
def calibrations(scene_id: UUID, sensor_id: UUID, db: DbSession) -> list[s.CalibrationRead]:
    sensor(db, scene_id, sensor_id)
    stmt = (
        select(Calibration).where(Calibration.sensor_id == sensor_id).order_by(Calibration.version)
    )
    return [calibration_read(c) for c in db.scalars(stmt)]


@router.get("/{scene_id}/elements", dependencies=viewer)
def elements(
    scene_id: UUID,
    db: DbSession,
    at: AwareDatetime | None = None,
    as_believed_at: AwareDatetime | None = None,
) -> list[s.ElementRead]:
    scene(db, scene_id)
    return visible_elements(db, scene_id, at or utcnow(), as_believed_at or utcnow())


@router.get("/{scene_id}/events", dependencies=viewer)
def events(
    scene_id: UUID,
    db: DbSession,
    at: AwareDatetime | None = None,
    as_believed_at: AwareDatetime | None = None,
) -> list[s.SceneEventRead]:
    return visible_events(db, scene_id, at, as_believed_at or utcnow(), require_live=True)


@router.get("/{scene_id}/versions", dependencies=viewer)
def versions(
    scene_id: UUID, db: SnapshotReader, as_believed_at: AwareDatetime | None = None
) -> list[s.RevisionRead]:
    stmt = (
        select(Revision)
        .where(Revision.scene_id == scene_id, visible_revision(db, scene_id, require_live=True))
        .order_by(Revision.version)
    )
    if as_believed_at:
        stmt = stmt.where(Revision.created_at <= as_believed_at)
    return [s.RevisionRead.model_validate(row) for row in db.scalars(stmt)]


@dataclass
class Prefetched:
    """What `append` would otherwise ask the database for each item of a batch.

    A live scan saves its surface 32 pieces at a time, and the database is a network round
    trip away: asked piece by piece, a batch took 3.5 s and every photo waited behind it.
    """

    #: Each named element's newest revision as of `now`: (version, op).
    current: dict[str, tuple[int, str]]
    #: Sensors that may no longer publish, with the reason.
    refused: dict[UUID, str]


def publishers_of(key: str, element: s.ElementCreate) -> set[UUID]:
    found = set()
    for ref in [key, *element.evidence_refs]:
        sid, _, _ = ref.removeprefix("kf:").partition(":")
        try:
            found.add(UUID(sid))
        except ValueError:
            continue
    return found


def refused_publishers(db: Session, scene_id: UUID, publishers: set[UUID]) -> dict[UUID, str]:
    if not publishers:
        return {}
    deleted = select(SceneScan.sensor_id).where(
        SceneScan.sensor_id.in_(publishers), SceneScan.deleted_at.is_not(None)
    )
    retired = select(Sensor.id).where(
        Sensor.scene_id == scene_id, Sensor.retired, Sensor.id.in_(publishers)
    )
    out = {key: "Scan deleted" for key in db.scalars(deleted) if key}
    return out | dict.fromkeys(db.scalars(retired), "Sensor retired")


def prefetch(
    db: Session, scene_id: UUID, values: list[s.RevisionCreate], now: datetime
) -> Prefetched | None:
    """For a batch of plain writes at `now`. None when an item needs `append`'s own reads."""
    if len(values) < 2 or any(
        value.op not in ("upsert", "remove") or value.effective_at is not None for value in values
    ):
        return None
    publishers: set[UUID] = set()
    keys = set()
    for value in values:
        key = value.element.id if value.op == "upsert" and value.element else value.id
        if key:
            keys.add(key)
        if value.element:
            publishers |= publishers_of(value.element.id, value.element)
    rows = db.execute(
        select(Revision.element_id, Revision.version, Revision.op)
        .where(
            Revision.scene_id == scene_id,
            Revision.element_id.in_(keys),
            Revision.effective_at <= now,
        )
        .distinct(Revision.element_id)
        .order_by(Revision.element_id, Revision.effective_at.desc(), Revision.version.desc())
    )
    return Prefetched(
        {key: (version, op) for key, version, op in rows.tuples() if key},
        refused_publishers(db, scene_id, publishers),
    )


def append(
    db: DbSession,
    head: Scene,
    value: s.RevisionCreate,
    now: datetime,
    *,
    model_publication: bool = False,
    known: Prefetched | None = None,
) -> Revision:
    # All callers, including internal scan transfers, pass this boundary.
    # Only modeling.publish opts in, inside its version/rollback transaction.
    if value.op in ("upsert", "remove"):
        element = value.element if value.op == "upsert" else None
        target = element.id if element else value.id or ""
        if target.startswith(MODEL_PREFIX) != model_publication or (
            element is not None and agent_layer(element.layer) != model_publication
        ):
            raise InvalidInputError("Reserved model element")
    scene_id = head.id
    head.version += 1
    effective = value.effective_at or now
    rev = Revision(
        scene_id=scene_id, version=head.version, created_at=now, op=value.op, effective_at=effective
    )
    content = None
    if value.preview_base64 is not None:
        if value.op != "upsert" or value.expected_version is None:
            raise InvalidInputError("Preview requires a conditional upsert")
        try:
            content = base64.b64decode(value.preview_base64, validate=True)
        except ValueError as exc:
            raise InvalidInputError("Invalid preview encoding") from exc
    if value.op in ("upsert", "remove"):
        key = value.element.id if value.op == "upsert" and value.element else value.id
        if not key or (value.op == "upsert" and not value.element):
            raise InvalidInputError("Missing element")
        rev.element_id = key
        # A scan may move while a worker still has frames in flight. Take
        # the same head lock as the move before accepting new evidence.
        if value.op == "upsert" and value.element:
            publishers = publishers_of(key, value.element)
            refused = known.refused if known else refused_publishers(db, scene_id, publishers)
            reasons = {refused[p] for p in publishers if p in refused}
            if reasons:
                raise ConflictError(max(reasons))
        if key == "tile:place" and value.element and value.op == "upsert":
            refs = [ref for ref in value.element.evidence_refs if ref.startswith("kf:")]
            if not refs or db.scalar(
                select(Revision.element_id).where(
                    Revision.scene_id == scene_id,
                    Revision.element_id.in_(refs),
                    Revision.op == "remove",
                )
            ):
                raise ConflictError("Place membership changed during fusion")
        if value.expected_version is not None:
            if known:
                version, op = known.current.get(key, (0, "remove"))
            else:
                db.flush()
                previous = db.scalar(
                    select(Revision)
                    .where(
                        Revision.scene_id == scene_id,
                        Revision.element_id == key,
                        Revision.effective_at <= effective,
                    )
                    .order_by(Revision.effective_at.desc(), Revision.version.desc())
                    .limit(1)
                )
                version, op = (previous.version, previous.op) if previous else (0, "remove")
            if value.expected_version != (version if op == "upsert" else 0):
                raise ConflictError("Element changed since preview was built")
        if known:
            known.current[key] = (head.version, value.op)
        if value.op == "upsert" and value.element:
            edited = any(getattr(value.element, name) not in (None, False) for name in s.MODEL_ONLY)
            if edited and not target.startswith(MODEL_PREFIX):
                raise InvalidInputError("Only agent model objects carry edits and object hints")
            if value.element.received_ms is None:
                # One server clock for every sensor: stamp receipt here.
                value.element.received_ms = int(now.timestamp() * 1000)
            db.add(
                Element(
                    scene_id=scene_id,
                    id=key,
                    version=head.version,
                    created_at=effective,
                    # Other elements' rows stay as they were before model edits existed.
                    data=value.element.model_dump(exclude=None if edited else set(s.MODEL_ONLY)),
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
            if prior.payload.get("source") == "live-people" and prior.kind in ("entered", "lost"):
                raise InvalidInputError("Temporary observations cannot be revised")
            if db.scalar(select(SceneEvent.id).where(SceneEvent.revises == event.revises)):
                raise ConflictError("Event already revised")
        rev.event_id = uuid4()
        rev.effective_at = event.time
        db.add(
            SceneEvent(
                id=rev.event_id, scene_id=scene_id, version=head.version, **event.model_dump()
            )
        )
    if content is not None:
        db.add(ScenePreview(scene_id=scene_id, version=rev.version, content=content))
    db.add(rev)
    return rev


@router.post("/{scene_id}/versions/batch", dependencies=operator)
def batch(
    scene_id: UUID,
    values: Annotated[list[s.RevisionCreate], Body(min_length=1, max_length=128)],
    db: DbSession,
    settings: SettingsDep,
) -> list[s.RevisionRead]:
    """Publish a rebuild, its event and any corrections at one belief instant."""
    with db.begin_nested():
        head = scene(db, scene_id, lock=True)
        now = utcnow()
        # Recheck under the head lock in case the roster grant is out of date.
        for value in values:
            item = value.element
            tagged = item is not None and item.source == "live-people"
            if (
                tagged
                and item
                and (item.layer != "live" or item.class_name not in ("person", "pet"))
            ):
                raise InvalidInputError("Invalid people observation")
            if (
                tagged or (value.event and value.event.payload.get("source") == "live-people")
            ) and not people_allowed(settings, head):
                raise ForbiddenError("People detection disabled")
        if any(value.event and value.event.kind in {"departed", "arrived"} for value in values):
            raise InvalidInputError("Reserved scan event")
        if any(value.event and value.event.kind == alerts.KIND for value in values):
            raise InvalidInputError("Reserved alert event")
        # A live worker can still have a keyframe or its first tile in flight at
        # Stop. expectedVersion=0 would succeed even after a remove. Serialize this
        # check with the swap, only for that phone's numeric live photo namespace.
        for value in values:
            item = value.element
            if value.op != "upsert" or item is None or item.layer != "photo":
                continue
            match = re.fullmatch(r"(?:tile:)?kf:([0-9a-f-]{36}):[0-9]+", item.id)
            if match and db.scalar(
                select(Element.version)
                .where(
                    Element.scene_id == scene_id,
                    Element.id.like(f"kf:{match[1]}:full%"),
                    Element.data["source"].as_string() == "capture",
                )
                .limit(1)
            ):
                raise ConflictError("Live photo layer already replaced")
        known = prefetch(db, scene_id, values, now)
        revisions = [append(db, head, value, now, known=known) for value in values]
        # A removal has no JSON payload. Link it to its explicit loss marker
        # so even a later sweep can distinguish it from an unrelated removal.
        for i, value in enumerate(values):
            loss = value.event
            if not (
                i
                and value.op == "event"
                and loss
                and loss.kind == "lost"
                and loss.payload.get("source") == "live-people"
            ):
                continue
            previous = revisions[i - 1]
            if (
                previous.op == "remove"
                and previous.effective_at == loss.time
                and loss.element_refs == [previous.element_id]
            ):
                previous.event_id = revisions[i].event_id
        db.flush()
        result = [s.RevisionRead.model_validate(row) for row in revisions]
    db.commit()
    return result


@router.post("/{scene_id}/versions", dependencies=operator)
def revise(
    scene_id: UUID, value: s.RevisionCreate, db: DbSession, settings: SettingsDep
) -> s.RevisionRead:
    return batch(scene_id, [value], db, settings)[0]


@router.get("/{scene_id}/snapshot", dependencies=viewer)
def snapshot(
    scene_id: UUID,
    db: SnapshotReader,
    at: AwareDatetime | None = None,
    as_believed_at: AwareDatetime | None = None,
) -> s.Snapshot:
    head = scene(db, scene_id)
    result = describe(db, head)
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
    roster: list[s.SensorRead] = []
    devices: dict[str, s.SensorRead] = {}
    moved_later: set[UUID] = set()
    cutoff = min(known, instant)
    rows = list(
        db.scalars(
            select(Sensor)
            .where(
                Sensor.scene_id == scene_id,
                Sensor.registered_at <= cutoff,
                Sensor.retired_at.is_(None) | (Sensor.retired_at > cutoff),
                Sensor.id.not_in(deleted_sensors(db, scene_id)),
            )
            # Newest first so a device's row carries its current sensor id.
            .order_by(Sensor.registered_at.desc(), Sensor.id)
        )
    )
    # Each sensor's newest calibration as of the cutoff, for all of them in one read.
    calibrations = (
        {
            cal.sensor_id: cal
            for cal in db.scalars(
                select(Calibration)
                .where(
                    Calibration.sensor_id.in_([row.id for row in rows]),
                    Calibration.created_at <= cutoff,
                )
                .distinct(Calibration.sensor_id)
                .order_by(Calibration.sensor_id, Calibration.version.desc())
            )
        }
        if rows
        else {}
    )
    for row in rows:
        if row.device_hash and (seen := devices.get(row.device_hash)):
            seen.aliases.append(row.id)
            continue
        cal = calibrations.get(row.id)
        item = s.SensorRead(
            id=row.id,
            name=row.name,
            kind=row.kind,
            simulated=row.simulated,
            bridge=row.bridge_slot is not None,
            calibration=calibration_read(cal) if cal else None,
            device_id=device_id(scene_id, row.device_hash) if row.device_hash else None,
        )
        if row.device_hash:
            devices[row.device_hash] = item
        roster.append(item)
    roster.sort(key=lambda r: r.name)
    scans = db.scalars(
        select(SceneScan)
        .where(
            SceneScan.scene_id == scene_id,
            SceneScan.started_at <= cutoff,
            SceneScan.deleted_at.is_(None),
        )
        .order_by(SceneScan.started_at)
    )
    records = {scan.id: s.ScanRead.model_validate(scan) for scan in scans}
    if as_believed_at:
        # Undo later ownership decisions, newest first. The operator's
        # paired revisions contain the immutable pre/post-registration poses.
        corrections = (
            select(SceneEvent)
            .where(
                SceneEvent.scene_id == scene_id,
                SceneEvent.time > known,
                SceneEvent.kind.in_(["arrived", "departed"]),
                SceneEvent.payload.has_key("scan"),
            )
            .order_by(SceneEvent.version.desc())
        )
        changes = db.scalars(corrections).all()
        gone = deleted_scans(db, changes)
        for event in changes:
            prior = s.ScanRead.model_validate(event.payload["scan"])
            if event.kind == "arrived":
                if prior.sensor_id:
                    moved_later.add(prior.sensor_id)
                records.pop(prior.id, None)
            elif prior.started_at <= cutoff and prior.id not in gone:
                records[prior.id] = prior
    for record in records.values():
        if record.stopped_at and record.stopped_at > cutoff:
            record.stopped_at = record.quality = record.build_job_id = None
    ordered = sorted(records.values(), key=lambda r: r.started_at)
    if at or as_believed_at:
        current = ordered[-1] if ordered else None
        result.upgrade_quality = None
        result.scan_id = current.id if current else None
        result.stopped_at = current.stopped_at if current else None
        result.capture_id = current.capture_id if current else None
        result.quality = current.quality if current else None
        result.build_job_id = current.build_job_id if current else None
    present = set() if at or as_believed_at else room_sensors.recent(scene_id)
    return s.Snapshot(
        present_sensor_ids=[r.id for r in rows if r.id in present],
        scans=ordered,
        scene=result,
        sensors=[sensor for sensor in roster if sensor.id not in moved_later],
        elements=visible_elements(db, scene_id, instant, known),
        events=visible_events(db, scene_id, at, known),
    )


@router.get("/{scene_id}/history", dependencies=viewer)
def history(scene_id: UUID, db: SnapshotReader, at: AwareDatetime) -> s.History:
    """The elements and sensors of a whole stretch of time around `at`, as known now.

    The timeline moves inside the stretch without asking again. `/snapshot?at=` answers one
    instant, so scrubbing with it read the whole place at every step."""
    scene(db, scene_id)
    start, end, rows = element_history(db, scene_id, at, utcnow())
    sensors = list(
        db.scalars(
            select(Sensor)
            .where(Sensor.scene_id == scene_id, Sensor.id.not_in(deleted_sensors(db, scene_id)))
            .order_by(Sensor.registered_at.desc(), Sensor.id)
        )
    )
    placed: dict[UUID, list[s.CalibrationRead]] = {}
    for cal in db.scalars(
        select(Calibration)
        .where(Calibration.sensor_id.in_([row.id for row in sensors]))
        .order_by(Calibration.version)
    ):
        placed.setdefault(cal.sensor_id, []).append(calibration_read(cal))
    return s.History(
        start=start,
        end=end,
        elements=rows,
        sensors=[
            s.HistorySensor(
                id=row.id,
                name=row.name,
                kind=row.kind,
                simulated=row.simulated,
                bridge=row.bridge_slot is not None,
                calibration=next(reversed(placed.get(row.id, [])), None),
                calibrations=placed.get(row.id, []),
                device_id=device_id(scene_id, row.device_hash) if row.device_hash else None,
                registered_at=row.registered_at,
                retired_at=row.retired_at,
            )
            for row in sensors
        ],
    )


def draw_enabled(settings: SettingsDep, place: Scene) -> bool:
    return settings.draw_view == "owner" and place.owner_id == FOUNDER_ACCOUNT_ID


def draw_owner(caller: gate.Caller) -> bool:
    return caller.kind in ("operator", "customer") and caller.owner_id == FOUNDER_ACCOUNT_ID


def mint(
    settings: SettingsDep,
    scene_id: UUID,
    role: str,
    participant: UUID | str,
    *,
    can_subscribe: bool = True,
    prepare_draw: bool = False,
) -> s.Grant:
    if not settings.livekit_url or not settings.livekit_api_key or not settings.livekit_api_secret:
        raise HTTPException(503, "Room unavailable")
    identity = f"{role}:{participant}"
    grants = api.VideoGrants(
        room_join=True,
        room=f"scene-{scene_id}",
        can_subscribe=can_subscribe,
        can_publish=role == "sensor",
        can_publish_sources=["camera"] if role == "sensor" else None,
        can_publish_data=True,
        can_update_own_metadata=False,
    )
    attributes = {"grantId": uuid4().hex}
    if prepare_draw:
        attributes["draw"] = "1"
    token = (
        api.AccessToken(settings.livekit_api_key, settings.livekit_api_secret)
        .with_identity(identity)
        .with_attributes(attributes)
        .with_ttl(timedelta(minutes=10))
        .with_grants(grants)
        .to_jwt()
    )
    return s.Grant(url=settings.livekit_url, token=token, identity=identity, scene_id=scene_id)


def operator_token(request: Request, settings: SettingsDep) -> bool:
    supplied = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    expected = settings.api_write_token or ""
    return bool(expected) and hmac.compare_digest(supplied.encode(), expected.encode())


@router.post("/{scene_id}/token", dependencies=viewer)
def room_grant(
    scene_id: UUID, value: s.GrantRequest, db: DbSession, settings: SettingsDep, request: Request
) -> s.Grant:
    agent = getattr(request.state, "api_credential", None) == "agent"
    if agent and (value.role != "worker" or value.sensor_id is not None):
        raise ForbiddenError("Modeling can only join as a worker.")
    place = scene(db, scene_id)
    if settings.organizations:
        gate.device_owner(db, place.owner_id)
    if getattr(request.state, "browser_device", None) and value.role != "viewer":
        raise UnauthorizedError("Viewer only")
    caller = gate.caller_of(request)
    if caller.kind == "customer" and value.role != "viewer":
        # Phone scanning as a customer comes with the phone's sign-in.
        raise ForbiddenError("Viewer only")
    if caller.place_key is not None:
        needs = {"sensor": "sensor:publish", "viewer": "place:view"}.get(value.role)
        if needs not in caller.place_key.scopes:
            raise ForbiddenError("This key cannot join as that.")
    live_service = caller.kind == "service" and caller.service == "live"
    if value.worker and (
        value.role != "worker" or not (live_service or operator_token(request, settings))
    ):
        # The live machine key or the legacy operator credential. Never a customer session.
        raise ForbiddenError("Only the live services join as a named worker.")
    participant: UUID | str = value.worker or uuid4()
    if value.role == "sensor":
        if not value.sensor_id:
            raise InvalidInputError("Missing sensorId")
        if settings.rights:
            from app.services import consents

            if (
                not settings.recording_version
                or request.headers.get("x-recording-consent") != settings.recording_version
            ):
                raise ForbiddenError("Recording consent required.")
            consents.record_guest(db, settings, scene_id, "web")
        participant = sensor(db, scene_id, value.sensor_id).id
    grant = mint(
        settings,
        scene_id,
        value.role,
        participant,
        can_subscribe=not agent,
        prepare_draw=value.role == "viewer"
        and draw_enabled(settings, place)
        and draw_owner(caller),
    )
    if value.role == "sensor":
        if settings.rights:
            db.commit()
        # A fixed camera can reconnect long after the supervisor went to sleep.
        live_wake.WAKER.nudge(settings)
    return grant


def visible_preview(
    db: Session, scene_id: UUID, version: int, *, lazy: bool = False
) -> ScenePreview:
    """The preview row if a reader may see it. `lazy`: its bytes load on first use of
    `content`, so a reader answered from a built variant never reads the blob."""
    scene(db, scene_id)
    options = [defer(ScenePreview.content)] if lazy else []
    row = db.get(ScenePreview, (scene_id, version), options=options)
    owner = db.scalar(
        select(Revision.element_id).where(
            Revision.scene_id == scene_id, Revision.version == version
        )
    )
    if row is None or (owner and publisher(owner) in hidden_publishers(db, scene_id)):
        raise NotFoundError("scene preview", version)
    return row


def preview_pixels(db: Session, row: ScenePreview) -> bytes:
    scene_id, version = row.scene_id, row.version
    content = blob_store.read(row)
    if content[:4] == b"T2KF":
        # Old video keyframes are turned and clipped; every reader gets sensor pixels.
        element = db.scalar(
            select(Element).where(Element.scene_id == scene_id, Element.version == version)
        )
        if element is not None:
            content = keyframes.cached(
                (str(scene_id), version), content, element.id, element.data.get("pose")
            )
    return content


#: `bytes=first-last`: the only kind of range our viewers ask for.
PART = re.compile(r"bytes=(\d{1,12})-(\d{1,12})")
#: The most one request brings of a model in detail blocks.
PART_MAX = 32 * 1024 * 1024
BLOCKS_MAGIC = b"TVBK"


def preview_part(row: ScenePreview, first: int, last: int) -> Response | None:
    """Part of a stored model. None for what is always sent whole: photos and live pieces,
    whose readers never ask, and whose stored bytes differ from the ones served."""
    if not row.object_key and row.content[:4] != BLOCKS_MAGIC:
        return None
    size = row.size_bytes if row.size_bytes is not None else len(row.content)
    headers = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
    if first > last or first >= size:
        return Response(status_code=416, headers={**headers, "Content-Range": f"bytes */{size}"})
    length = min(last + 1, size, first + PART_MAX) - first
    content = blob_store.read_part(row, first, length)
    headers["Content-Range"] = f"bytes {first}-{first + len(content) - 1}/{size}"
    return Response(
        content, status_code=206, media_type="application/octet-stream", headers=headers
    )


@router.get(
    "/{scene_id}/previews/{version}",
    dependencies=viewer,
    response_class=Response,
    responses={200: {"content": {"application/octet-stream": {}}}},
)
def preview(
    scene_id: UUID,
    version: int,
    db: DbSession,
    settings: SettingsDep,
    max: Annotated[int | None, Query(ge=32, le=place_lod.PHOTO_MAX)] = None,
    if_none_match: Annotated[str | None, Header(include_in_schema=False)] = None,
    part: Annotated[str | None, Header(alias="Range", include_in_schema=False)] = None,
) -> Response:
    redirect = settings.preview_redirect
    row = visible_preview(db, scene_id, version, lazy=max is not None or redirect)
    # A finished model in object storage is written once per version, so a browser may keep
    # it. It asks here before every use (`no-cache`), and the checks above have just passed:
    # a deleted scan or a lost right still answers 404, never the kept copy.
    model = f'"{row.object_key}"' if row.object_key and max is None else None
    kept = {"Cache-Control": "private, no-cache", "ETag": model} if model else {}
    if model and not redirect and model in re.split(r"\s*,\s*", if_none_match or ""):
        return Response(status_code=304, headers=kept)
    if redirect and (url := blob_store.presigned_url(row)):
        # A finished model in object storage: the browser fetches it from the bucket,
        # not through this machine. The link lasts minutes; nothing caches it.
        return Response(
            status_code=307, headers={"Location": url, "Cache-Control": "private, no-store"}
        )
    span = PART.fullmatch(part or "") if max is None else None
    if span and (answer := preview_part(row, int(span[1]), int(span[2]))) is not None:
        return answer
    built = keyframes.peek((str(scene_id), version, max)) if max else None
    content = built if built is not None else preview_pixels(db, row)
    if built is None and max and content.startswith(b"T2KF"):
        longest = max
        content = keyframes.variant(
            (str(scene_id), version, longest),
            content,
            lambda: place_lod.small_keyframe(content, longest),
        )
    headers = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
    if max is None:
        # The held-out split's input: the stored bytes, before any read-time correction.
        headers[held_split.HEADER] = held_split.digest(row.content).hex()
    headers.update(kept)
    return Response(content, media_type="application/octet-stream", headers=headers)


#: Surface pieces per request, and the bytes after which the rest are left to ask for again.
CHUNKS_MAX = 128
CHUNKS_BYTES = 8 * 1024 * 1024


@router.get(
    "/{scene_id}/chunks",
    dependencies=viewer,
    response_class=Response,
    responses={200: {"content": {"application/octet-stream": {}}}},
)
def chunks(
    scene_id: UUID,
    db: DbSession,
    versions: Annotated[list[int], Query(min_length=1, max_length=CHUNKS_MAX)],
) -> Response:
    """Many mesh chunks in one answer: for each, u32 version, u32 length (little endian)
    and its `/previews/{version}` bytes. A chunk that is gone, hidden or past the size
    limit is absent."""
    scene(db, scene_id)
    hidden = hidden_publishers(db, scene_id)
    rows = db.execute(
        select(ScenePreview, Revision.element_id)
        .join(
            Revision,
            (Revision.scene_id == ScenePreview.scene_id)
            & (Revision.version == ScenePreview.version),
        )
        .where(
            ScenePreview.scene_id == scene_id,
            ScenePreview.version.in_(versions),
            Revision.element_id.like("mesh:%"),
        )
        .order_by(ScenePreview.version)
    )
    parts: list[bytes] = []
    total = 0
    for row, element_id in rows.tuples():
        if publisher(element_id or "") in hidden:
            continue
        content = blob_store.read(row)
        if parts and total + len(content) > CHUNKS_BYTES:
            break
        total += len(content)
        parts += [struct.pack("<II", row.version, len(content)), content]
    return Response(
        b"".join(parts),
        media_type="application/octet-stream",
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.post("/phone/{scan_id}/stop", dependencies=[RequireWriteOrPhoneKey])
def stop_scan(
    scan_id: UUID,
    request: Request,
    db: DbSession,
    background: BackgroundTasks,
    value: s.ScanStop | None = None,
) -> s.SceneRead:
    # Match and transfer take the scan advisory lock, then the place, then
    # the visit. Serialize the founding decision across visits in that order.
    lock_scan(db, scan_id)
    scan = db.get(SceneScan, scan_id)
    if scan is None or scan.deleted_at:
        raise NotFoundError("scan", scan_id)
    check_scan(request, scan)
    head = scene(db, scan.scene_id, lock=True)
    db.refresh(scan, with_for_update=True)
    if scan.deleted_at or scan.scene_id != head.id:
        raise NotFoundError("scan", scan_id)
    scan_build.authorize(head, phone=request.state.api_credential == "phone")
    if not scan.stopped_at:
        now = utcnow()
        # A repaired phone recording may have ended days before its first Stop.
        scan.stopped_at = (
            min(now, max(scan.started_at, value.stopped_at)) if value and value.stopped_at else now
        )
        if scan.result == "pending":
            # A named place without a fit never became registered, unless it
            # is the place's first visit (a new paired place): that one sets
            # the frame. Other pending scans own their provisional room.
            if scan.method != "direct":
                scan.result = "new"
            elif founding(db, head.id, scan.id):
                scan.result, scan.method = "new", "origin"
            else:
                scan.result, scan.method = "unregistered", "explicit-unregistered"
                scan.placement, scan.uncertainty_deg = "approximate", 180.0
            scan.seed = None
        db.commit()
        if scan.capture_id is None:
            factory = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
            background.add_task(realign_without_upload, factory, scan.scene_id, scan.id)
    return describe(db, head, scan)


def realign_without_upload(factory: sessionmaker[Session], place: UUID, scan_id: UUID) -> None:
    """A scan stopped with no archive gets no photo pass or mesh build, whose finish
    re-aligns its place (worker/runner.py `_realign`): re-align it on its live keyframes.

    A background task, after Stop has committed and answered, in its own session. The
    comparison (`place_graph.compare`, bounded in scans and seconds) holds no lock; only
    `apply_plan` takes the place, re-checks and writes. Best effort: a refusal or failure
    is a log line, and the manual re-align (POST /places/{id}/scans/{scanId}/realign)
    stays. Not durable: a restart in between drops it, like the worker wake.
    """
    with factory() as db:
        try:
            plan = place_graph.compare(db, place, scan_id)
            db.rollback()  # end the read: the write below starts with the lock
            lock_scan(db, scan_id)
            place_graph.apply_plan(db, plan)
            db.commit()
        except (ConflictError, InvalidInputError, NotFoundError) as error:
            db.rollback()
            logger.warning("Scene re-align skipped for scan %s: %s", scan_id, error)
        except Exception:
            db.rollback()
            logger.exception("Scene re-align failed for scan %s", scan_id)


@router.post("/{scene_id}/build", dependencies=[RequireBuild])
def build_scan(
    scene_id: UUID, value: s.ScanBuild, request: Request, db: DbSession, background: BackgroundTasks
) -> s.SceneRead:
    head = scene(db, scene_id, lock=True)
    scan_build.authorize(head, phone=request.state.api_credential == "phone")
    # Build 41 sends only the shared credential. Even a single stopped scan
    # is ambiguous if another phone is still recording in the same place.
    stmt = select(SceneScan).where(SceneScan.scene_id == scene_id, SceneScan.deleted_at.is_(None))
    if value.scan_id:
        stmt = stmt.where(SceneScan.id == value.scan_id)
    if value.sensor_id:
        stmt = stmt.where(SceneScan.sensor_id == value.sensor_id)
    matches = db.scalars(stmt.limit(2).with_for_update()).all()
    if not matches and (value.scan_id or value.sensor_id):
        raise NotFoundError("scan", value.scan_id or value.sensor_id)
    if len(matches) != 1:
        raise ConflictError("Build requires scanId or sensorId unless the place has one scan")
    (scan,) = matches
    check_scan(request, scan)
    if (
        request.state.api_credential == "browser"
        and scan.device_hash != request.state.browser_device
    ):
        raise NotFoundError("scan", scan.id)
    if not scan.stopped_at:
        raise ConflictError("Scan still recording")
    if scan.quality == "fast" and value.quality in ("high", "max"):
        scan_build.upgrade(db, scan, value.quality, background)
        return describe(db, head, scan)
    if scan.quality and scan.quality != value.quality:
        raise ConflictError("Quality already selected")
    scan.quality = value.quality
    if value.keep_improving is not None:
        head.keep_improving = value.keep_improving
    scan_build.dispatch(db, scan, background)
    db.commit()
    return describe(db, head, scan)


def owned_scan(
    db: Session, request: Request, scene_id: UUID, scan_id: UUID, *, lock: bool = False
) -> SceneScan:
    """A visit of this place the caller may act on (the same rules as Build)."""
    head = scene(db, scene_id, lock=lock)
    scan_build.authorize(head, phone=request.state.api_credential == "phone")
    stmt = select(SceneScan).where(
        SceneScan.id == scan_id, SceneScan.scene_id == scene_id, SceneScan.deleted_at.is_(None)
    )
    found = db.scalar(stmt.with_for_update() if lock else stmt)
    if found is None:
        raise NotFoundError("scan", scan_id)
    check_scan(request, found)
    if (
        request.state.api_credential == "browser"
        and found.device_hash != request.state.browser_device
    ):
        raise NotFoundError("scan", scan_id)
    return found


@router.get("/{scene_id}/scans/{scan_id}/progress", dependencies=[RequireBuild])
def scan_progress_read(
    scene_id: UUID, scan_id: UUID, request: Request, db: DbSession
) -> s.ScanProgress:
    return scan_progress.progress(db, owned_scan(db, request, scene_id, scan_id))


@router.post("/{scene_id}/scans/{scan_id}/upload-progress", dependencies=[RequireBuild])
def upload_progress(
    scene_id: UUID, scan_id: UUID, value: s.UploadProgress, request: Request, db: DbSession
) -> s.ScanProgress:
    """The phone's count of its bundle upload, at most every 2 s; the last value is served."""
    found = owned_scan(db, request, scene_id, scan_id, lock=True)
    # Concurrent reports can finish out of order. A new multipart clears this watermark.
    if (
        value.confirmed_bytes is not None
        and found.upload_confirmed_bytes is not None
        and value.confirmed_bytes < found.upload_confirmed_bytes
    ):
        return scan_progress.progress(db, found)
    found.upload_confirmed_bytes = value.confirmed_bytes
    found.upload_bytes_per_second = value.bytes_per_second
    found.upload_fraction = value.fraction
    found.upload_reported_at = utcnow()
    db.commit()
    return scan_progress.progress(db, found)


@router.get("/{scene_id}/scans/{scan_id}/improve-options", dependencies=[RequireBuild])
def improve_options(
    scene_id: UUID, scan_id: UUID, request: Request, db: DbSession
) -> s.ImproveOptions:
    return scan_improve.options(owned_scan(db, request, scene_id, scan_id))


@router.post("/{scene_id}/scans/{scan_id}/improve", dependencies=[RequireBuild], status_code=202)
def improve_scan(
    scene_id: UUID,
    scan_id: UUID,
    value: s.ImproveRequest,
    request: Request,
    db: DbSession,
    settings: SettingsDep,
    background: BackgroundTasks,
) -> s.ImproveAccepted:
    found = owned_scan(db, request, scene_id, scan_id, lock=True)
    return scan_improve.improve(db, found, value, settings, background)


@router.get("/{scene_id}/activity", dependencies=viewer)
def scene_activity(
    scene_id: UUID,
    db: SnapshotReader,
    start: Annotated[AwareDatetime | None, Query(alias="from")] = None,
    end: Annotated[AwareDatetime | None, Query(alias="to")] = None,
) -> s.Activity:
    return activity.activity(db, scene_id, start, end)


@router.post("/{scene_id}/scans/{scan_id}/events", dependencies=[RequireBuild], status_code=202)
def scan_event(
    scene_id: UUID, scan_id: UUID, value: s.ScanEvent, request: Request, db: DbSession
) -> s.ScanEventAccepted:
    """A phone-side event of its own scan, kept as a scene event (kind = type).

    `relocalized`: a scan that loaded a saved ARWorldMap found its place in it again.
    Under the place lock, place_graph.on_relocalized links the scan to the map's scan
    (a no-op when the claim does not hold); the scene event keeps what the phone said,
    camera pose included (column-major, scan ARKit frame), either way.
    """
    if request.state.api_credential == "browser":
        raise UnauthorizedError("Phone operation")
    head = scene(db, scene_id, lock=True)
    found = owned_scan(db, request, scene_id, scan_id, lock=True)
    payload = {
        "scanId": str(found.id),
        "relocalizedAt": value.relocalized_at.isoformat(),
        "cameraPose": list(value.camera_pose),
    }
    rev = append(
        db,
        head,
        s.RevisionCreate(
            op="event",
            event=s.EventCreate(
                kind=value.type,
                sensor_id=found.sensor_id,
                element_refs=[str(found.sensor_id)] if found.sensor_id else [],
                payload=payload,
                time=value.relocalized_at,
            ),
        ),
        utcnow(),
    )
    place_graph.on_relocalized(db, found, value.relocalized_at, list(value.camera_pose))
    db.commit()
    assert rev.event_id is not None
    return s.ScanEventAccepted(id=rev.event_id)
