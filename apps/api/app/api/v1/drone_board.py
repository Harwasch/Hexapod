"""One owner mailbox alongside the guide. A winning tap attests only to the
frozen proposal. Only the flight phone can check it and publish a new map.
"""

from datetime import timedelta
from typing import Literal, Self
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import AwareDatetime, Field, ValidationError, field_validator, model_validator
from shapely.geometry import Polygon

from app.api.deps import DbSession, RequireWriteToken, SettingsDep
from app.api.v1 import drone, scenes
from app.models import AskRun
from app.models.base import utcnow
from app.models.scene import SceneScan
from app.schemas.base import CamelModel
from app.schemas.drone_mission import Coordinate, Identifier, MissionOutline, Percent
from app.schemas.scene import DroneObservation
from app.services.errors import ConflictError, NotFoundError

router = APIRouter(
    prefix="/scenes/{scene_id}/mission/{scan_id}", tags=["scenes"], dependencies=[RequireWriteToken]
)
FORMAT = "drone-board-v1"


class DroneQuestion(CamelModel):
    id: Identifier
    target: Identifier
    battery_percent: Percent
    expires_at: AwareDatetime


class DroneMap(CamelModel):
    leg: int = Field(strict=True, ge=0, le=255)
    sequence: int = Field(strict=True, ge=0, le=2**31 - 1)
    scan: list[MissionOutline] = Field(min_length=1, max_length=64)
    may_fly: list[MissionOutline] = Field(min_length=1, max_length=64)
    avoid: list[MissionOutline] = Field(max_length=64)
    done: list[Identifier] = Field(max_length=64)
    found: list[MissionOutline] = Field(max_length=64)
    height_limit: Coordinate | None = None
    question: DroneQuestion | None = None

    @field_validator("question", mode="before")
    @classmethod
    def optional_question(cls, raw: object) -> DroneQuestion | None:
        if raw is None:
            return None
        try:
            return DroneQuestion.model_validate(raw)
        except ValidationError:
            return None

    @model_validator(mode="after")
    def consistent(self) -> Self:
        for group in [self.scan, self.may_fly, self.avoid, self.found]:
            if len({a.id for a in group}) != len(group):
                raise ValueError("Duplicate outline")
        if not set(self.done).issubset(a.id for a in self.scan):
            raise ValueError("Unknown completed area")
        if {a.id for a in self.found}.intersection(
            a.id for a in self.scan + self.avoid + self.may_fly
        ):
            raise ValueError("Area already assigned")
        if self.question and not self.can_ask(self.question.target):
            self.question = None
        return self

    def can_ask(self, target: str) -> bool:
        # Connectivity is enough for a question. The phone alone can approve
        # flight and publish new permissions after checking the full airframe.
        area = next((a for a in self.found if a.id == target), None)
        if not area or area.source != "found" or area.floor is None or area.ceiling is None:
            return False
        floor, ceiling = area.floor, area.ceiling
        error = area.error
        if self.height_limit is not None and ceiling + error > self.height_limit:
            return False
        shape = Polygon(area.outline)
        if any(shape.distance(Polygon(a.outline)) <= error + a.error for a in self.avoid):
            return False

        def fits(a: MissionOutline, *, parcel: bool) -> bool:
            gap = a.error + error
            if (
                a.floor is not None
                and a.ceiling is not None
                and (floor <= a.floor + gap or ceiling >= a.ceiling - gap)
            ):
                return False
            boundary = Polygon(a.outline)
            if parcel:
                return bool(boundary.contains(shape) and shape.distance(boundary.boundary) > gap)
            return bool(boundary.intersects(shape))

        parcels = [a for a in self.scan + self.may_fly if a.source == "parcel"]
        return any(fits(a, parcel=False) for a in self.may_fly) and (
            not parcels or any(fits(a, parcel=True) for a in parcels)
        )


class DroneAnswer(CamelModel):
    leg: int = Field(strict=True, ge=0, le=255)
    question_id: Identifier
    choice: Literal["scan", "notNow", "dontAsk"]
    shown: MissionOutline


class DroneReceipt(CamelModel):
    answer: DroneAnswer
    won: bool


class DroneBoard(CamelModel):
    now: AwareDatetime
    areas: DroneMap | None = None
    picture_version: int | None = None
    answer: DroneAnswer | None = None
    muted: bool = False


class Mailbox(DroneBoard):
    # Bound memory even on a long flight. Older IDs cannot reopen a question.
    used: list[str] = Field(default_factory=list)
    asked: AwareDatetime | None = None


def open_board(
    scene_id: UUID,
    scan_id: UUID,
    db: DbSession,
    settings: SettingsDep,
    request: Request,
    response: Response,
    *,
    lock: bool,
) -> tuple[AskRun, Mailbox, int, DroneObservation | None]:
    response.headers["Cache-Control"] = "no-store"
    head = drone.place(scene_id, db, settings, request, lock=lock)
    scan = db.get(SceneScan, scan_id, populate_existing=True)
    if (
        not scan
        or scan.scene_id != scene_id
        or scan.stopped_at
        or scan.deleted_at
        or not scan.sensor_id
        or scenes.sensor(db, scene_id, scan.sensor_id).kind != "drone"
    ):
        raise NotFoundError("mission", scan_id)
    # Same storage as the guide budget, in a disjoint namespace. No pictures,
    # bearer tokens or mission records in the guest-visible scene history.
    key = f"drone-board/{scene_id}/{scan_id}"
    record = db.get(AskRun, key, populate_existing=True)
    if not record:
        record = AskRun(id=key, request_hash=FORMAT, state="complete", events=[])
    if record.request_hash != FORMAT:
        raise ConflictError("Invalid board")
    now = utcnow()
    board = Mailbox.model_validate(record.request) if record.request else Mailbox(now=now)
    board.now = now
    if not lock:
        return record, board, 0, None
    row = db.scalar(drone.log_rows(head, scan.sensor_id).limit(1))
    if not row:
        raise ConflictError("No picture")
    current = drone.observation(row).drone
    if (
        not current
        or current.tracking != "locked"
        or current.flight != "flying"
        or now - row.created_at >= timedelta(seconds=3)
        or now.timestamp() * 1000 - current.captured_ms >= 3000
    ):
        raise ConflictError("Not live")
    if board.areas and current.leg != board.areas.leg:
        board = Mailbox(now=now)
    return record, board, row.version, current


def save(db: DbSession, record: AskRun, board: Mailbox) -> None:
    record.request = board.model_dump(mode="json")
    db.add(record)
    scenes.save(db)


@router.get("")
def latest(
    scene_id: UUID,
    scan_id: UUID,
    db: DbSession,
    settings: SettingsDep,
    request: Request,
    response: Response,
) -> DroneBoard:
    return open_board(scene_id, scan_id, db, settings, request, response, lock=False)[1]


@router.put("")
def publish(
    scene_id: UUID,
    scan_id: UUID,
    value: DroneMap,
    db: DbSession,
    settings: SettingsDep,
    request: Request,
    response: Response,
) -> DroneBoard:
    record, board, version, current = open_board(
        scene_id, scan_id, db, settings, request, response, lock=True
    )
    if not current:
        raise ConflictError("Not live")
    prior = board.areas
    if prior == value:
        return board
    if (
        value.leg != current.leg
        or value.sequence != current.sequence
        or (prior and value.sequence <= prior.sequence)
    ):
        raise ConflictError("Out of order")
    q = value.question
    old = prior.question if prior else None
    if q and not board.now < q.expires_at <= board.now + timedelta(seconds=30):
        value.question = None
    elif q and old and old.id == q.id:
        if not prior or q != old or proposal(value) != proposal(prior):
            value.question = None
    elif q:
        if (
            board.muted
            or q.id in board.used
            or len(board.used) >= 256
            or (board.asked and board.now - board.asked < timedelta(minutes=1))
        ):
            value.question = None
        else:
            board.used.append(q.id)
            board.asked = board.now
            board.answer = None
            board.picture_version = version
    if not value.question:
        board.picture_version = None
    board.areas = value
    save(db, record, board)
    return board


def proposal(areas: DroneMap) -> MissionOutline:
    return next(a for a in areas.found if areas.question and a.id == areas.question.target)


@router.post("/answer")
def answer(
    scene_id: UUID,
    scan_id: UUID,
    value: DroneAnswer,
    db: DbSession,
    settings: SettingsDep,
    request: Request,
    response: Response,
) -> DroneReceipt:
    record, board, _, _ = open_board(scene_id, scan_id, db, settings, request, response, lock=True)
    areas = board.areas
    if (
        not areas
        or not areas.question
        or value.leg != areas.leg
        or value.question_id != areas.question.id
        or value.shown != proposal(areas)
    ):
        raise ConflictError("Different proposal")
    if board.answer:
        return DroneReceipt(answer=board.answer, won=False)
    if board.now >= areas.question.expires_at:
        raise ConflictError("Expired")
    board.answer = value
    board.muted = value.choice == "dontAsk"
    save(db, record, board)
    return DroneReceipt(answer=value, won=True)
