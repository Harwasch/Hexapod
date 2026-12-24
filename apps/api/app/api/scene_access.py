"""Browser access is opt-in on place routes. Never accept it as an operator key."""

from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.api.deps import DbSession, SettingsDep, require_scene_operator, require_write_or_phone_key
from app.models.scene import PhonePlace
from app.services import browser_pairing, phone_key
from app.services.errors import NotFoundError, UnauthorizedError

Viewer = Annotated[
    HTTPAuthorizationCredentials | None,
    Depends(
        HTTPBearer(
            auto_error=False,
            scheme_name="sceneViewer",
            description="Operator or scoped browser credential.",
        )
    ),
]
Builder = Annotated[
    HTTPAuthorizationCredentials | None,
    Depends(
        HTTPBearer(
            auto_error=False,
            scheme_name="sceneBuilder",
            description="Operator, phone or scoped browser credential.",
        )
    ),
]


def browser(
    request: Request,
    settings: SettingsDep,
    db: DbSession,
    credentials: HTTPAuthorizationCredentials | None,
) -> str | None:
    if credentials is None or not credentials.credentials.startswith(browser_pairing.PREFIX):
        return None
    if not phone_key.enabled(settings):
        raise UnauthorizedError("Browser unavailable")
    device = browser_pairing.authenticate(db, credentials.credentials)
    request.state.api_credential = "browser"
    request.state.browser_device = device
    return device


def check_place(db: DbSession, scene_id: UUID, device: str) -> None:
    if db.scalar(browser_pairing.places(device).where(PhonePlace.scene_id == scene_id)) is None:
        raise NotFoundError("scene", scene_id)


def collection(
    request: Request, settings: SettingsDep, db: DbSession, credentials: Viewer
) -> str | None:
    device = browser(request, settings, db, credentials)
    if not device:
        require_scene_operator(request, settings, credentials)
    return device


Scope = Annotated[str | None, Depends(collection)]


def view(scene_id: UUID, db: DbSession, device: Scope) -> None:
    if device:
        check_place(db, scene_id, device)


def action(request: Request, settings: SettingsDep, db: DbSession, credentials: Builder) -> None:
    if not browser(request, settings, db, credentials):
        require_write_or_phone_key(request, settings, credentials)


def build(
    scene_id: UUID, request: Request, db: DbSession, _: Annotated[None, Depends(action)]
) -> None:
    if request.state.api_credential == "browser":
        check_place(db, scene_id, request.state.browser_device)


viewer = [Depends(view)]
RequireBuild = Depends(build)
RequireWake = Depends(action)
