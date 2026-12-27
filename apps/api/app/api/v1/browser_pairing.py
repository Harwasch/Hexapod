from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import AwareDatetime, Field
from sqlalchemy import Select, select

from app.api.deps import DbSession, LimitPairing, RequireWriteOrPhoneKey, SettingsDep
from app.api.v1.phone import RequirePhoneKey
from app.models.scene import BrowserSession
from app.schemas.base import CamelModel
from app.schemas.scene import PairingRedeem
from app.services import browser_pairing as service
from app.services import phone_device, place_pairing
from app.services.errors import NotFoundError, UnauthorizedError

router = APIRouter(prefix="/places/pairing/browser", tags=["places"])
NO_STORE = {"Cache-Control": "no-store"}


class BrowserChallenge(CamelModel):
    code: str
    qr_svg: str
    expires_at: AwareDatetime
    poll_token: str


class BrowserPoll(CamelModel):
    poll_token: str = Field(min_length=1, max_length=128)


class BrowserToken(CamelModel):
    token: str


class BrowserDetails(CamelModel):
    label: str


class BrowserRead(BrowserDetails):
    id: UUID
    issued_at: AwareDatetime


@router.post("", status_code=201)
def create(request: Request, db: DbSession, response: Response) -> BrowserChallenge:
    row, code, poll = service.issue(db, request.headers.get("user-agent", ""))
    result = BrowserChallenge(
        code=place_pairing.display(code),
        qr_svg=place_pairing.qr("hex://authorize?code=" + code),
        expires_at=row.expires_at,
        poll_token=poll,
    )
    db.commit()
    response.headers.update(NO_STORE)
    return result


@router.post("/details", dependencies=[RequirePhoneKey, LimitPairing])
def details(
    value: PairingRedeem, request: Request, db: DbSession, response: Response
) -> BrowserDetails:
    service.paired_device(db, phone_device.device_hash(request))
    response.headers.update(NO_STORE)
    return BrowserDetails(label=service.pending(db, value.code).label)


@router.post("/approve", dependencies=[RequirePhoneKey, LimitPairing], status_code=204)
def approve(value: PairingRedeem, request: Request, db: DbSession) -> None:
    device = service.paired_device(db, phone_device.device_hash(request))
    row = service.pending(db, value.code)
    row.device_hash = device
    db.commit()


@router.post(
    "/poll",
    response_model=BrowserToken,
    responses={202: {"description": "Pending"}, 410: {"description": "Expired or consumed"}},
)
def poll(value: BrowserPoll, db: DbSession, response: Response) -> BrowserToken | Response:
    token = service.collect(db, value.poll_token)
    db.commit()
    if token is None:
        return Response(status_code=202, headers=NO_STORE)
    response.headers.update(NO_STORE)
    return BrowserToken(token=token)


def owned(request: Request, settings: SettingsDep, db: DbSession) -> Select[tuple[BrowserSession]]:
    stmt = select(BrowserSession).where(BrowserSession.issued_at.is_not(None))
    if request.state.api_credential == "phone":
        device = service.paired_device(db, phone_device.device_hash(request))
        stmt = stmt.where(BrowserSession.device_hash == device)
    elif not settings.api_write_token:
        raise UnauthorizedError("Owner credential required")
    return stmt


@router.get("", dependencies=[RequireWriteOrPhoneKey])
def sessions(
    request: Request, settings: SettingsDep, db: DbSession, response: Response
) -> list[BrowserRead]:
    response.headers.update(NO_STORE)
    stmt = owned(request, settings, db).order_by(BrowserSession.issued_at.desc())
    return [BrowserRead.model_validate(row) for row in db.scalars(stmt)]


@router.delete("/{session_id}", dependencies=[RequireWriteOrPhoneKey], status_code=204)
def revoke(session_id: UUID, request: Request, settings: SettingsDep, db: DbSession) -> None:
    row = db.scalar(
        owned(request, settings, db).where(BrowserSession.id == session_id).with_for_update()
    )
    if row is None:
        raise NotFoundError("browser", session_id)
    db.delete(row)
    db.commit()
