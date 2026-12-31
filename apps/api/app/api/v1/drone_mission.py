from uuid import UUID, uuid4

from fastapi import APIRouter, Request, Response

from app.api import gate
from app.api.deps import DbSession, RequireWriteToken, SettingsDep
from app.api.v1 import drone, scenes
from app.models.ask import AskRun
from app.models.scene import SceneScan
from app.schemas.base import CamelModel
from app.schemas.drone_mission import Advice, Candidate, Coordinate, GuideRequest, Point, Proposal
from app.services import drone_mission
from app.services.errors import ConflictError, NotFoundError

router = APIRouter(tags=["scenes"], dependencies=[RequireWriteToken])
FORMAT = "drone-outline-v1"


class Review(CamelModel):
    revision: UUID
    shown: Proposal


class OutlineReview(Review):
    """Owner review only. Never a flight map, launch command or permission."""

    candidates: list[Candidate]
    phone_north: Point | None
    height_limit: Coordinate
    reviewed: bool = False

    def confirm(self, value: Review) -> None:
        if (
            self.revision != value.revision
            or self.shown != value.shown
            or self.shown.question
            or not self.shown.scan
            or not 0 < self.shown.height_limit <= self.height_limit
        ):
            raise ConflictError("Different outline")
        self.reviewed = True


def planning(
    scene_id: UUID,
    scan_id: UUID,
    db: DbSession,
    settings: SettingsDep,
    request: Request,
    response: Response,
    *,
    lock: bool,
) -> AskRun:
    response.headers["Cache-Control"] = "no-store"
    if gate.caller_of(request).kind not in ("operator", "customer"):
        raise NotFoundError("mission", scene_id)
    drone.place(scene_id, db, settings, request, lock=lock)
    scan = db.get(SceneScan, scan_id, populate_existing=True)
    if (
        not scan
        or scan.scene_id != scene_id
        or scan.deleted_at
        or scan.stopped_at
        or not scan.sensor_id
        or scenes.sensor(db, scene_id, scan.sensor_id).kind != "drone"
    ):
        raise NotFoundError("scan", scan_id)
    key = f"drone-outline/{scene_id}/{scan_id}"
    row = db.get(AskRun, key, populate_existing=True)
    if not row:
        return AskRun(id=key, request_hash=FORMAT, state="complete", events=[])
    if row.request_hash != FORMAT:
        raise ConflictError("Invalid review")
    return row


@router.post("/scenes/{scene_id}/mission")
def mission(
    scene_id: UUID,
    value: GuideRequest,
    db: DbSession,
    settings: SettingsDep,
    request: Request,
    response: Response,
) -> Proposal | Advice:
    """Use the same server-registered drone scan ID for planning and in-flight advice."""
    planning(scene_id, value.scan_id, db, settings, request, response, lock=False)
    reply = drone_mission.guide(db, settings, value)
    if isinstance(reply, Proposal):
        # Never hold the scene lock during a guide call. Retain only geometry,
        # not the owner's words or pictures. A new proposal needs a new tap.
        row = planning(scene_id, value.scan_id, db, settings, request, response, lock=True)
        row.request = OutlineReview(
            revision=uuid4(),
            candidates=value.candidates,
            phone_north=value.phone_north,
            height_limit=value.height_limit,
            shown=reply,
        ).model_dump(mode="json")
        db.add(row)
        scenes.save(db)
    return reply


@router.get("/scenes/{scene_id}/mission/{scan_id}/outline")
def outline(
    scene_id: UUID,
    scan_id: UUID,
    db: DbSession,
    settings: SettingsDep,
    request: Request,
    response: Response,
) -> OutlineReview | None:
    row = planning(scene_id, scan_id, db, settings, request, response, lock=False)
    return OutlineReview.model_validate(row.request) if row.request else None


@router.post("/scenes/{scene_id}/mission/{scan_id}/outline")
def review_outline(
    scene_id: UUID,
    scan_id: UUID,
    value: Review,
    db: DbSession,
    settings: SettingsDep,
    request: Request,
    response: Response,
) -> OutlineReview:
    row = planning(scene_id, scan_id, db, settings, request, response, lock=True)
    if not row.request:
        raise ConflictError("No outline")
    plan = OutlineReview.model_validate(row.request)
    plan.confirm(value)
    row.request = plan.model_dump(mode="json")
    scenes.save(db)
    return plan
