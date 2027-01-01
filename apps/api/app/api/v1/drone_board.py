"""One owner mailbox alongside the guide. A winning tap attests only to the
frozen proposal. Only the flight phone can check it and publish a new map.
"""

from datetime import timedelta
from typing import Literal, Self
from uuid import UUID, uuid4

from fastapi import APIRouter, Request, Response
from pydantic import AwareDatetime, Field, ValidationError, field_validator, model_validator
from shapely.geometry import Polygon

from app.api.deps import DbSession, RequireWriteToken, SettingsDep
from app.api.gate import caller_of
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


Opening = Literal["door", "gate", "land"]


class DroneQuestion(CamelModel):
    opening: Opening | None = None
    picture_ms: int | None = Field(default=None, strict=True, ge=0, le=2**53 - 1)
    id: Identifier
    target: Identifier
    battery_percent: Percent
    expires_at: AwareDatetime

    @model_validator(mode="after")
    def paired(self) -> Self:
        if (self.opening is None) != (self.picture_ms is None):
            raise ValueError("Missing opening picture")
        return self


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
    picture_ms: int | None = Field(
        default=None, strict=True, ge=0, le=2**53 - 1, exclude_if=lambda v: v is None
    )
    passage: Literal["cantFit", "entered"] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )


class OpeningProgress(CamelModel):
    target: Identifier
    name: str
    opening: Opening
    state: Literal["waiting", "cantFit", "entered"]


class DroneReceipt(CamelModel):
    answer: DroneAnswer
    won: bool
    phone_decided: bool = False


class DroneBoard(CamelModel):
    openings: list[OpeningProgress] = Field(default_factory=list)
    now: AwareDatetime
    areas: DroneMap | None = None
    picture_version: int | None = None
    answer: DroneAnswer | None = None
    muted: bool = False
    phone_decided: bool = False


class Mailbox(DroneBoard):
    # Bound memory even on a long flight. Older IDs cannot reopen a question.
    used: list[str] = Field(default_factory=list)
    asked: AwareDatetime | None = None
    # The native publisher generates a fresh private UUID. Give browsers a
    # different ID for the same frozen outline, even in losing POST receipts.
    web_id: str | None = None
    frozen: MissionOutline | None = None
    prompt: DroneQuestion | None = None
    asked_openings: list[str] = Field(default_factory=list)
    # Only yeses from the phone can receive a subsequent passage report.
    accepted: dict[str, DroneAnswer] = Field(default_factory=dict)

    def for_web(self) -> DroneBoard:
        # Project only the public fields. Never serialize the ID history.
        areas, answer = self.areas, self.answer
        if areas and areas.question:
            question = (
                areas.question.model_copy(update={"id": self.web_id}) if self.web_id else None
            )
            areas = areas.model_copy(update={"question": question})
        if answer:
            answer = answer.model_copy(update={"question_id": self.web_id}) if self.web_id else None
        return DroneBoard(
            now=self.now,
            openings=self.openings,
            areas=areas,
            answer=answer,
            picture_version=self.picture_version,
            muted=self.muted,
            phone_decided=self.phone_decided,
        )

    def from_phone(self, question_id: str) -> bool:
        return bool(self.web_id and self.used and self.used[-1] == question_id)


def is_browser(request: Request) -> bool:
    return caller_of(request).kind == "browser" or any(
        name in {"origin", "referer"} or name.startswith("sec-fetch-") for name in request.headers
    )


def open_board(
    scene_id: UUID,
    scan_id: UUID,
    db: DbSession,
    settings: SettingsDep,
    request: Request,
    response: Response,
    *,
    lock: bool,
    outcome_id: str | None = None,
) -> tuple[AskRun, Mailbox, int, DroneObservation | None, int | None]:
    response.headers["Cache-Control"] = "no-store"
    head = drone.place(scene_id, db, settings, request, lock=lock)
    scan = db.get(SceneScan, scan_id, populate_existing=True)
    if (
        not scan
        or scan.scene_id != scene_id
        or (scan.stopped_at and lock)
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
        return record, board, 0, None, None
    row = db.scalar(drone.log_rows(head, scan.sensor_id).limit(1))
    if not row:
        raise ConflictError("No picture")
    current = drone.observation(row).drone
    if not current:
        raise ConflictError("Not live")
    if board.areas and current.leg != board.areas.leg:
        board = Mailbox(now=now, asked_openings=board.asked_openings)
    # A delayed outcome records a decision already made on this leg. Only
    # new requests and map updates require a fresh, locked picture.
    if outcome_id and (board.from_phone(outcome_id) or outcome_id in board.accepted):
        return record, board, row.version, current, row.data.get("device_ms")
    if (
        current.tracking != "locked"
        or current.flight != "flying"
        or now - row.created_at >= timedelta(seconds=3)
        or now.timestamp() * 1000 - current.captured_ms >= 3000
    ):
        raise ConflictError("Not live")
    return record, board, row.version, current, row.data.get("device_ms")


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
    return open_board(scene_id, scan_id, db, settings, request, response, lock=False)[1].for_web()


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
    record, board, version, current, device_ms = open_board(
        scene_id, scan_id, db, settings, request, response, lock=True
    )
    if not current or is_browser(request):
        raise ConflictError("Phone required")
    prior = board.areas
    if prior == value:
        return board if value.question else board.for_web()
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
            or q.target in board.asked_openings
            or (q.opening and len(board.asked_openings) >= 256)
            or (q.opening and (q.picture_ms != device_ms or not current.intrinsics))
            or len(board.used) >= 256
            or (board.asked and board.now - board.asked < timedelta(minutes=1))
        ):
            value.question = None
        else:
            if q.opening:
                board.asked_openings.append(q.target)
            board.prompt = q
            board.web_id = str(uuid4())
            board.frozen = proposal(value)
            board.phone_decided = False
            board.used.append(q.id)
            board.asked = board.now
            board.answer = None
            board.picture_version = version
    if not value.question and not (board.prompt and board.prompt.opening):
        board.picture_version = None
    board.areas = value
    save(db, record, board)
    return board if value.question else board.for_web()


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
    native_id = None if is_browser(request) else value.question_id
    record, board, _, current, _ = open_board(
        scene_id,
        scan_id,
        db,
        settings,
        request,
        response,
        lock=True,
        outcome_id=native_id,
    )
    areas = board.areas
    if value.passage:
        prior_yes = board.accepted.get(native_id or "")
        if not prior_yes or value.model_copy(update={"passage": None}) != prior_yes:
            raise ConflictError("Unknown passage")
        result = next(r for r in board.openings if r.target == value.shown.id)
        if result.state != "waiting":
            if result.state != value.passage:
                raise ConflictError("Already reported")
            return DroneReceipt(answer=value, won=False, phone_decided=True)
        result.state = value.passage
        save(db, record, board)
        return DroneReceipt(answer=value, won=True, phone_decided=True)
    phone = native_id is not None and board.from_phone(native_id)
    prompt = board.prompt
    if (
        not areas
        or value.leg != areas.leg
        or (not phone and value.question_id != board.web_id)
        or value.shown != board.frozen
        or value.picture_ms != (prompt.picture_ms if prompt else None)
    ):
        raise ConflictError("Different proposal")
    if not phone and (not areas.question or board.now >= areas.question.expires_at):
        raise ConflictError("Closed")
    if board.answer and (board.phone_decided or not phone):
        prior = board.answer.model_copy(update={"question_id": value.question_id})
        return DroneReceipt(answer=prior, won=False, phone_decided=board.phone_decided)
    if phone and prompt and prompt.opening:
        if (
            board.now >= prompt.expires_at
            or not current
            or current.flight != "flying"
            or current.tracking != "locked"
        ):
            raise ConflictError("Closed")
        if value.choice == "scan":
            board.accepted[value.question_id] = value
            board.openings.append(
                OpeningProgress(
                    target=value.shown.id,
                    name=value.shown.name,
                    opening=prompt.opening,
                    state="waiting",
                )
            )
    board.answer = value.model_copy(update={"question_id": board.used[-1]})
    board.phone_decided = phone
    board.muted = phone and value.choice == "dontAsk"
    save(db, record, board)
    return DroneReceipt(answer=value, won=True, phone_decided=phone)
