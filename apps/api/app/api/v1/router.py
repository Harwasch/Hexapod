from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from app.api.property_memory import router as property_router
from app.api.v1 import (
    account,
    agent,
    agent_runs,
    alerts,
    artifacts,
    ask,
    assets,
    browser_camera,
    browser_pairing,
    captures,
    draw,
    drone,
    drone_board,
    drone_mission,
    imagery,
    ion,
    jobs,
    land,
    land_actions,
    land_archive_images,
    land_documents,
    land_features,
    land_image_registrations,
    land_knowledge,
    land_rasters,
    land_solar,
    land_surveys,
    land_views,
    layers,
    live,
    mcp,
    modeling,
    phone,
    place_records,
    places,
    plans,
    public,
    recipes,
    reports,
    research,
    scan_requests,
    scenarios,
    scene_library,
    scenes,
    sim,
    sites,
    storage,
    system,
    tapo,
    text,
    workspace_missions,
    workspaces,
)
from app.schemas.common import Problem
from app.worlds.customization import router as worlds_customization_router
from app.worlds.intelligence import router as worlds_intelligence_router
from app.worlds.reconstruction import router as worlds_reconstruction_router
from app.worlds.router import router as worlds_router

ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    # 401 is documented API-wide rather than per route: it is the shared write token's
    # answer on mutating endpoints and on reads outside a phone key's scope.
    401: {"model": Problem, "description": "Missing or wrong write token"},
    404: {"model": Problem, "description": "Not found"},
    409: {"model": Problem, "description": "Conflict"},
    422: {"model": Problem, "description": "Validation error"},
}

api_v1 = APIRouter(prefix="/api/v1", responses=ERROR_RESPONSES)
api_v1.include_router(system.router)
api_v1.include_router(account.router)
api_v1.include_router(sites.router)
api_v1.include_router(assets.router)
api_v1.include_router(layers.router)
api_v1.include_router(ion.router)
api_v1.include_router(agent.router)
api_v1.include_router(agent_runs.router)
api_v1.include_router(plans.router)
api_v1.include_router(captures.router)
api_v1.include_router(phone.router)
api_v1.include_router(jobs.router)
api_v1.include_router(live.router)
api_v1.include_router(mcp.router)
api_v1.include_router(artifacts.router)
api_v1.include_router(recipes.router)
api_v1.include_router(storage.router)
api_v1.include_router(worlds_router)
api_v1.include_router(worlds_intelligence_router)
api_v1.include_router(worlds_reconstruction_router)
api_v1.include_router(worlds_customization_router)
api_v1.include_router(land.router)
api_v1.include_router(land_rasters.router)
api_v1.include_router(land_knowledge.router)
api_v1.include_router(land_image_registrations.router)
api_v1.include_router(land_archive_images.router)
api_v1.include_router(workspaces.router)
api_v1.include_router(workspace_missions.router)
api_v1.include_router(research.router)
api_v1.include_router(public.router)
api_v1.include_router(reports.router)
api_v1.include_router(scan_requests.router)

api_v1.include_router(scenarios.router)

api_v1.include_router(land_features.router)

api_v1.include_router(land_actions.router)

api_v1.include_router(land_documents.router)

api_v1.include_router(land_surveys.router)

api_v1.include_router(land_solar.router)

api_v1.include_router(land_views.router)

api_v1.include_router(imagery.router)
api_v1.include_router(text.router)

api_v1.include_router(ask.router)

api_v1.include_router(property_router)
api_v1.include_router(scenes.router)
api_v1.include_router(drone.router)
api_v1.include_router(drone_board.router)
api_v1.include_router(draw.router)
api_v1.include_router(drone_mission.router)
api_v1.include_router(tapo.router)
api_v1.include_router(scene_library.router)
api_v1.include_router(modeling.router)
api_v1.include_router(modeling.shared)
api_v1.include_router(sim.router)
api_v1.include_router(places.router)
api_v1.include_router(browser_pairing.router)
api_v1.include_router(browser_camera.router)
api_v1.include_router(browser_camera.guests)
api_v1.include_router(places.place_router)
api_v1.include_router(alerts.router)
api_v1.include_router(place_records.router)
api_v1.include_router(place_records.scene_router)
