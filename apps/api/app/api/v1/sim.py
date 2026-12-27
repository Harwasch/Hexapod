"""The Simulator's robots: the physics scene of a place."""

from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Response
from fastapi.responses import JSONResponse

from app.api.deps import DbSession, SettingsDep
from app.api.scene_access import viewer
from app.api.v1.scenes import scene
from app.schemas.sim import SimManifest
from app.services import sim_scenes, worker_wake

router = APIRouter(prefix="/scenes/{scene_id}/sim", tags=["scenes"], dependencies=viewer)


@router.get("/manifest", response_model=SimManifest)
def manifest(
    scene_id: UUID, db: DbSession, settings: SettingsDep, background: BackgroundTasks
) -> Response:
    """What a simulated robot can drive on and bump into here. The first read of a place, or of
    one that changed, queues the conversion: 404 `sim_pending` until it is done, then ask again.
    `X-Sim-Pending: 1` marks an answer whose changed objects are still being converted."""
    scene(db, scene_id)
    try:
        value, fresh, queued = sim_scenes.read(db, scene_id)
    except sim_scenes.SceneMissingError as missing:
        if missing.queued:
            # Not a background task: those are dropped when the answer is an error.
            worker_wake.start_soon(settings)
        raise
    if queued:
        background.add_task(worker_wake.after_cancel, settings)
    headers = {"Cache-Control": "private, no-store"}
    if not fresh:
        headers["X-Sim-Pending"] = "1"
    return JSONResponse(value, headers=headers)
