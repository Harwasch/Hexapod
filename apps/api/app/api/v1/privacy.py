"""Personal choices and the selected organization's retention and support settings."""

from dataclasses import replace
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Body, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import Field, StrictBool
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.routing import Match, Mount
from starlette.types import Scope

from app.api.deps import DbSession, SettingsDep, Storage
from app.api.gate import lock_member
from app.api.v1.account import SignedIn, delete_me, own_place
from app.config import Settings
from app.models.account import FOUNDER_ACCOUNT_ID, AccessLog, Account, Person, SupportGrant
from app.models.base import utcnow
from app.models.privacy import AccountErasure
from app.models.scene import Scene
from app.schemas.organizations import DecisionsRequired, DeletePerson, Email, Model
from app.services import account_deletion, audit, consents, data_export, place_retention
from app.services.errors import ConflictError, ForbiddenError, NotFoundError

router = APIRouter(prefix="/privacy", tags=["privacy"])
Surface = Literal["web", "phone"]


def versions(settings: Settings) -> dict[str, str]:
    return {
        "recording": settings.recording_version,
        "provider": settings.provider_version,
        "openai": settings.openai_version,
        "drawProvider": settings.draw_provider_version,
    }


@router.get("/capabilities")
def capabilities(response: Response, settings: SettingsDep) -> dict[str, Any]:
    """Public rollout settings only. The relative link opens on the configured web origin."""
    response.headers["Cache-Control"] = "no-store"
    return {
        "guestScans": settings.guest_scans,
        "organizations": settings.organizations,
        "authSelfHosted": settings.auth_self_hosted,
        "dataExport": settings.rights,
        "legalLive": settings.legal_live,
        "billing": settings.billing != "off",
        "versions": versions(settings),
        "purposes": {
            "provider": "Anthropic — modeling and alerts",
            "openai": "OpenAI — modeling review and finish",
            "drawProvider": "World Labs — Draw views",
        },
        "delete_on_web": "/scene.html?account=privacy",
    }


class Document(Model):
    document: Literal["Terms", "Privacy"]
    version: str = Field(min_length=1, max_length=64)


class Agreement(Model):
    terms: list[Document] = Field(min_length=1, max_length=2)
    surface: Surface


class Choice(Model):
    type: Literal["recording", "provider", "openai", "drawProvider"]
    enabled: StrictBool
    version: str | None = Field(default=None, max_length=64)
    surface: Surface = "web"


class Retention(Model):
    type: Literal["retention"]
    days: Literal[30, 90, 365] | None


class Support(Model):
    type: Literal["support"]
    place: UUID | None
    hours: Literal[24, 72]


class Export(Model):
    type: Literal["export"]


class DeleteAccount(DeletePerson):
    type: Literal["delete"]


@router.post("/cancel", status_code=204)
def cancel(db: DbSession, caller: SignedIn) -> None:
    assert caller.person_id
    from app.services import billing

    account_deletion.cancel(db, caller.person_id)
    db.commit()
    billing.after_deletion(db)


class Revoke(Model):
    type: Literal["revoke"]
    id: UUID


class PendingDocument(Document):
    path: str


class PendingPrivacy(Model):
    terms: list[PendingDocument]
    deletion_at: datetime | None = None


class ProviderChoice(Model):
    name: str
    enabled: bool


class PrivacyPlace(Model):
    id: UUID
    name: str


class PrivacyGrant(PrivacyPlace):
    expires_at: datetime


class SupportVisit(Model):
    id: str
    name: str
    at: datetime


class PrivacySupport(Model):
    places: list[PrivacyPlace]
    grants: list[PrivacyGrant]
    visits: list[SupportVisit]
    next_visit: str | None = None


class DeletionImpact(Model):
    erase_at: datetime
    items: list[str]


class ExportStatus(Model):
    state: Literal["Preparing", "Ready", "Failed"]
    parts: list[UUID]
    expires_at: datetime | None = None


class PrivacyRead(Model):
    versions: dict[str, str]
    recording: bool
    retention: Literal[30, 90, 365] | None
    provider: ProviderChoice | None = None
    openai: ProviderChoice | None = None
    draw_provider: ProviderChoice | None = None
    support: PrivacySupport | None = None
    deletion: DeletionImpact | None = None
    export: ExportStatus | None = None


@router.get("/pending", response_model=PendingPrivacy, response_model_exclude_unset=True)
def pending(db: DbSession, settings: SettingsDep, caller: SignedIn) -> dict[str, Any]:
    assert caller.person_id
    ticket = db.scalar(select(AccountErasure).where(AccountErasure.person_id == caller.person_id))
    if ticket:
        return {"terms": [], "deletionAt": ticket.requested_at + place_retention.RETENTION}
    return {"terms": consents.pending(db, settings, caller.person_id)}


def locked_person(db: Session, person_id: UUID) -> Person:
    person = db.get(Person, person_id, with_for_update=True, populate_existing=True)
    if not person or person.deleted_at:
        raise ForbiddenError("Account unavailable.")
    return person


@router.post("/agree", status_code=204)
def agree(value: Agreement, db: DbSession, settings: SettingsDep, caller: SignedIn) -> None:
    assert caller.person_id and caller.owner_id
    locked_person(db, caller.person_id)
    expected = consents.pending(db, settings, caller.person_id)
    if sorted((t.document, t.version) for t in value.terms) != sorted(
        (t["document"], t["version"]) for t in expected
    ):
        raise ConflictError("Documents changed.")
    for t in value.terms:
        consents.decide(
            db, caller.owner_id, caller.person_id, t.document, t.version, value.surface, True
        )
    db.commit()


def places(db: Session, org: Account) -> dict[UUID, str]:
    return dict(
        db.execute(
            select(Scene.id, Scene.name)
            .where(Scene.owner_id == org.id, Scene.deleted_at.is_(None))
            .order_by(Scene.id)
        )
        .tuples()
        .all()
    )


def support(db: Session, org: Account, before: int | None) -> dict[str, Any]:
    names = places(db, org)
    grants = db.scalars(
        select(SupportGrant).where(
            SupportGrant.owner_id == org.id,
            SupportGrant.revoked_at.is_(None),
            SupportGrant.expires_at > utcnow(),
        )
    )
    history = select(AccessLog).where(AccessLog.owner_id == org.id)
    if before is not None:
        history = history.where(AccessLog.id < before)
    visits = db.scalars(history.order_by(AccessLog.id.desc()).limit(51)).all()
    return {
        "places": [{"id": key, "name": name} for key, name in names.items()],
        "grants": [
            {"id": g.id, "name": names.get(g.scene_id, "Deleted place"), "expiresAt": g.expires_at}
            for g in grants
        ],
        "visits": [
            {"id": str(v.id), "name": names.get(v.scene_id, "Deleted place"), "at": v.at}
            for v in visits[:50]
        ],
        **({"nextVisit": str(visits[49].id)} if len(visits) > 50 else {}),
    }


@router.get("", response_model=PrivacyRead, response_model_exclude_unset=True)
def privacy(
    db: DbSession,
    settings: SettingsDep,
    caller: SignedIn,
    before_visit: Annotated[int | None, Query(alias="beforeVisit", ge=1, le=2**63 - 1)] = None,
) -> dict[str, Any]:
    org = db.get_one(Account, caller.owner_id)
    person = caller.person_id
    result: dict[str, Any] = {
        "versions": versions(settings),
        "recording": bool(
            consents.current(db, person, consents.RECORDING, settings.recording_version)
        ),
        "retention": org.settings.get("rawDays"),
    }
    if person and (impact := account_deletion.impact(db, db.get_one(Person, person))):
        result["deletion"] = impact
    if person and (job := data_export.status(db, person)):
        result["export"] = job
    if settings.provider_version:
        result["provider"] = {
            "name": consents.PROVIDER,
            "enabled": bool(
                consents.current(db, person, consents.PROVIDER, settings.provider_version)
            ),
        }
    if settings.openai_version:
        result["openai"] = {
            "name": consents.OPENAI,
            "enabled": bool(consents.current(db, person, consents.OPENAI, settings.openai_version)),
        }
    if org.id == FOUNDER_ACCOUNT_ID and settings.draw_provider_version:
        result["drawProvider"] = {
            "name": consents.DRAW_PROVIDER,
            "enabled": bool(
                consents.current(db, person, consents.DRAW_PROVIDER, settings.draw_provider_version)
            ),
        }
    if caller.role in ("owner", "admin"):
        result["support"] = support(db, org, before_visit)
    return result


@router.post(
    "", status_code=204, response_model=None, responses={409: {"model": DecisionsRequired}}
)
def change(
    request: Request,
    value: Annotated[
        Choice | Retention | Support | Revoke | DeleteAccount | Export, Body(discriminator="type")
    ],
    db: DbSession,
    settings: SettingsDep,
    caller: SignedIn,
) -> Response | None:
    assert caller.person_id
    if isinstance(value, DeleteAccount):
        # Use the same locked membership decisions, notification and freshness checks as /me.
        home = db.get_one(Person, caller.person_id).legacy_account_id
        if not home:
            raise ConflictError("Personal account unavailable.")
        response = delete_me(db, replace(caller, owner_id=home), request, settings, value)
        return response if isinstance(response, Response) else Response(status_code=204)
    leaving = isinstance(value, Export) or (isinstance(value, Choice) and not value.enabled)
    org = lock_member(db, caller, leaving=leaving)
    from app.services import entitlements

    if not leaving and entitlements.read_only(settings, org):
        raise ForbiddenError("Organization is read only.")
    person = locked_person(db, caller.person_id)
    if not leaving and consents.pending(db, settings, person.id):
        raise ForbiddenError("Agreement required.")
    if isinstance(value, Export):
        data_export.request(db, person)
    elif isinstance(value, Choice):
        if value.type == "drawProvider" and org.id != FOUNDER_ACCOUNT_ID:
            raise ForbiddenError("Draw unavailable.")
        name, version = {
            "recording": (consents.RECORDING, settings.recording_version),
            "provider": (consents.PROVIDER, settings.provider_version),
            "openai": (consents.OPENAI, settings.openai_version),
            "drawProvider": (consents.DRAW_PROVIDER, settings.draw_provider_version),
        }[value.type]
        if value.enabled and (not version or value.version != version):
            raise ConflictError("Review the current choice.")
        consents.decide(db, org.id, person.id, name, version, value.surface, value.enabled)
    elif isinstance(value, Retention):
        if caller.role != "owner":
            raise ForbiddenError("Owner required.")
        org.settings = {**org.settings, "rawDays": value.days}
        audit.record(db, org.id, "retention.changed", org.id)
    else:
        if caller.role not in ("owner", "admin"):
            raise ForbiddenError("Admin required.")
        now = utcnow()
        if isinstance(value, Support):
            ids = places(db, org)
            if value.place and value.place not in ids:
                raise NotFoundError("place", value.place)
            for key in [value.place] if value.place else ids:
                own_place(db, caller, key)
                grant = SupportGrant(
                    owner_id=org.id,
                    scene_id=key,
                    reason="Support",
                    created_at=now,
                    expires_at=now + timedelta(hours=value.hours),
                )
                db.add(grant)
                db.flush()
                audit.record(db, org.id, "support.granted", grant.id)
        else:
            row = db.get(SupportGrant, value.id, with_for_update=True)
            if not row or row.owner_id != org.id or row.revoked_at:
                raise NotFoundError("grant", value.id)
            row.revoked_at = now
            audit.record(db, org.id, "support.revoked", row.id)
    db.commit()
    return None


class RecordAction(Model):
    email: Email
    reason: str = Field(min_length=1, max_length=200, pattern=r"\S")
    action: Literal["find", "export", "delete"]


@router.post("/records")
def records(value: RecordAction, db: DbSession, storage: Storage, response: Response) -> Any:
    from app.services import privacy_records

    response.headers["Cache-Control"] = "private, no-store"
    requests, reports = privacy_records.find(db, value.email, value.action)
    if value.action == "delete":
        privacy_records.remove(db, storage, requests, value.email)
        db.commit()
        return Response(status_code=204, headers={"Cache-Control": "no-store"})
    data = privacy_records.details(db, requests, reports)
    if value.action == "export":
        file = privacy_records.archive(storage, data, requests)
        db.commit()
        return StreamingResponse(
            privacy_records.chunks(file),
            media_type="application/zip",
            headers={
                "Cache-Control": "no-store",
                "Content-Disposition": 'attachment; filename="records.zip"',
            },
        )
    db.commit()
    return data


@router.get("/export/{part}")
def download(part: UUID, caller: SignedIn, db: DbSession, storage: Storage) -> StreamingResponse:
    from collections.abc import Iterator
    from contextlib import closing

    assert caller.person_id
    key = data_export.download(db, caller.person_id, part)

    def stream() -> Iterator[bytes]:
        with closing(storage.open_object(key)) as body:
            while block := body.read(data_export.BLOCK):
                yield block

    return StreamingResponse(
        stream(),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="teloverse-{part}.zip"',
            "Cache-Control": "private, no-store",
        },
    )


def recovery(request: Request) -> Response:
    """After rollback only a verified customer with an open ticket reaches this handler."""
    from fastapi.responses import JSONResponse
    from fastapi.security.utils import get_authorization_scheme_param

    from app.api.gate import LazyDb, identify
    from app.services import customer_auth
    from app.services.errors import UnauthorizedError

    scheme, bearer = get_authorization_scheme_param(request.headers.get("authorization"))
    if scheme.lower() != "bearer" or not customer_auth.looks_like_jwt(bearer):
        raise HTTPException(404)
    settings = request.app.state.settings
    session = LazyDb(request)
    try:
        try:
            caller = identify(request, settings, session)
        except (UnauthorizedError, NotFoundError):
            raise HTTPException(404) from None
        if caller.kind != "customer" or not caller.person_id:
            raise NotFoundError("deletion", "")
        request.state.caller = caller
        db = session()
        audit.context(db, request)
        if request.method == "POST":
            cancel(db, caller)
            return Response(status_code=204, headers={"Cache-Control": "no-store"})
        row = pending(db, settings, caller)
        if "deletionAt" not in row:
            raise NotFoundError("deletion", "")
        return JSONResponse(
            {"terms": [], "deletionAt": row["deletionAt"].isoformat()},
            headers={"Cache-Control": "no-store"},
        )
    finally:
        session.close()


class RecoveryMount(Mount):
    """Match only the two exit operations, leaving all other routes untouched."""

    def matches(self, scope: Scope) -> tuple[Match, Scope]:
        if (scope.get("method"), scope.get("path")) not in {
            ("GET", self.path + "/pending"),
            ("POST", self.path + "/cancel"),
        }:
            return Match.NONE, {}
        return super().matches(scope)
