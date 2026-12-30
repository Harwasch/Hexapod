from uuid import UUID

from fastapi import APIRouter, Request, Response

from app.api import gate
from app.api.deps import DbSession, RequireWriteToken, SettingsDep
from app.api.v1 import scenes
from app.models.account import FOUNDER_ACCOUNT_ID
from app.models.scene import SceneScan
from app.schemas.drone_mission import Advice, GuideRequest, Proposal
from app.services import drone_mission
from app.services.errors import NotFoundError

router = APIRouter(tags=["scenes"])


@router.post("/scenes/{scene_id}/mission", dependencies=[RequireWriteToken])
def mission(
    scene_id: UUID,
    value: GuideRequest,
    db: DbSession,
    settings: SettingsDep,
    request: Request,
    response: Response,
) -> Proposal | Advice:
    """Use the same server-registered drone scan ID for planning and in-flight advice."""
    head = scenes.scene(db, scene_id)
    caller = gate.caller_of(request)
    if (
        settings.drone_scans == "off"
        or caller.kind not in ("operator", "customer")
        or head.owner_id != caller.owner_id
        or (settings.drone_scans == "owner" and head.owner_id != FOUNDER_ACCOUNT_ID)
    ):
        raise NotFoundError("mission", scene_id)
    scan = db.get(SceneScan, value.scan_id)
    if (
        not scan
        or scan.scene_id != scene_id
        or scan.deleted_at
        or scan.stopped_at
        or not scan.sensor_id
        or scenes.sensor(db, scene_id, scan.sensor_id).kind != "drone"
    ):
        raise NotFoundError("scan", value.scan_id)
    response.headers["Cache-Control"] = "no-store"
    return drone_mission.guide(db, settings, value)
