"""The signed-in account: who am I, delete me, and per-place keys and support access.

Ownership of the place in each path is checked by app.api.gate before these run.
Keys and support grants are the owner's alone: we never mint or extend them for a
customer's place while looking at it under their grant.
"""

from __future__ import annotations

import hmac
from contextlib import closing
from datetime import timedelta
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from pydantic.alias_generators import to_camel
from sqlalchemy import CursorResult, select, text, update
from sqlalchemy.orm import Session

from app.api.deps import DbSession, SettingsDep, limit_pairing
from app.api.gate import Caller, LazyDb, caller_of, lock_member
from app.models.account import (
    FOUNDER_ACCOUNT_ID,
    Account,
    Membership,
    Person,
    PlaceKey,
    SupportGrant,
)
from app.models.base import utcnow
from app.models.scan_request import ScanRequest
from app.models.scene import Scene
from app.schemas import organizations as schema
from app.schemas.common import Problem
from app.services import (
    account_deletion,
    audit,
    billing,
    customer_auth,
    invite_mail,
    organizations,
    place_keys,
    recent_signin,
    signin,
)
from app.services.errors import (
    ConflictError,
    ForbiddenError,
    KeysUnavailableError,
    NotFoundError,
    UnauthorizedError,
)
from app.services.ratelimit import limits_of

router = APIRouter(tags=["account"])


class _Model(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, from_attributes=True)


class Me(_Model):
    account_id: UUID
    email: str | None
    places: int
    #: False until POST /me/age; the app asks before anything else.
    age_confirmed: bool
    min_age: int
    #: The account that owns every place made before customer sign-in.
    founder: bool


class AgeConfirmation(_Model):
    #: "I am at least min_age years old."
    confirmed: bool


class FounderLink(_Model):
    operator_token: str = Field(min_length=1, max_length=512)


class KeyRequest(_Model):
    label: str = Field(min_length=1, max_length=80)
    scopes: list[str] = Field(min_length=1, max_length=4)
    ttl_s: int = Field(default=86_400, ge=60, le=30 * 86_400)


class KeyRead(_Model):
    id: UUID
    label: str
    scopes: list[str]
    created_at: object
    expires_at: object
    revoked_at: object | None
    last_used_at: object | None


class IssuedKey(KeyRead):
    key: str


class SupportRequest(_Model):
    reason: str = Field(min_length=1, max_length=200)
    hours: int = Field(default=72, ge=1, le=24 * 14)


class SupportRead(_Model):
    id: UUID
    reason: str
    created_at: object
    expires_at: object
    revoked_at: object | None


#: Documents the credential. app.api.gate verified it before this route runs.
customer_session = HTTPBearer(
    auto_error=False,
    scheme_name="customerSession",
    description="A Neon Auth session JWT (customers) or the operator write token.",
)


def signed_in(
    request: Request,
    _: Annotated[HTTPAuthorizationCredentials | None, Depends(customer_session)],
) -> Caller:
    caller = caller_of(request)
    if caller.owner_id is None or caller.kind not in ("customer", "operator"):
        raise UnauthorizedError("Sign in to continue.")
    return caller


SignedIn = Annotated[Caller, Depends(signed_in)]


def own_place(db: DbSession, caller: Caller, scene_id: UUID) -> Scene:
    row = db.get(Scene, scene_id)
    if row is None or row.deleted_at is not None:
        raise NotFoundError("scene", scene_id)
    if row.owner_id != caller.owner_id:
        # Reached under a support grant: looking is allowed, granting is not.
        raise ForbiddenError("Only the owner can do this.")
    return row


@router.get("/me")
def me(db: DbSession, settings: SettingsDep, caller: SignedIn) -> Me:
    account = db.get(Account, caller.owner_id)
    places = (
        []
        if caller.missing_policy
        else db.scalars(
            select(Scene.id).where(Scene.owner_id == caller.owner_id, Scene.deleted_at.is_(None))
        ).all()
    )
    confirmed = caller.age_confirmed
    return Me(
        account_id=caller.owner_id,
        email=caller.email if caller.person_id else account.email if account else None,
        places=len(places),
        age_confirmed=confirmed,
        min_age=settings.customer_min_age,
        founder=caller.owner_id == FOUNDER_ACCOUNT_ID,
    )


@router.post("/me/founder", dependencies=[Depends(limit_pairing)])
def link_founder(value: FounderLink, db: DbSession, settings: SettingsDep, caller: SignedIn) -> Me:
    """Tie this sign-in to the founder account, for someone who also holds the operator
    token: the places made before sign-in then open on any device they sign in on."""
    expected = None if settings.staff_login else settings.api_write_token
    if (
        caller.kind != "customer"
        or not expected
        or not hmac.compare_digest(value.operator_token.encode(), expected.encode())
    ):
        raise ForbiddenError("That key can't link this sign-in.")
    if caller.person_id and caller.owner_id != FOUNDER_ACCOUNT_ID:
        org = lock_member(db, caller)
        person = db.get_one(Person, caller.person_id)
        organizations.sole_personal(db, org, person)
        founder = organizations.locked(db, FOUNDER_ACCOUNT_ID)
        previous = db.scalar(select(Person).where(Person.principal_id == founder.principal_id))
        if previous and previous.id != person.id:
            old = db.get(Membership, (founder.id, previous.id))
            if old:
                organizations.revoke_issued(db, founder.id, previous.id)
                organizations.remove_grants(db, founder.id, previous)
                db.delete(old)
                audit.record(db, founder.id, "membership.removed", previous.id)
        for request_id in db.scalars(
            update(ScanRequest)
            .where(ScanRequest.owner_id == org.id)
            .values(owner_id=founder.id)
            .returning(ScanRequest.id)
        ):
            audit.record(db, founder.id, "request.transferred", request_id)
        customer_auth.link_founder(db, org.id)
        if previous and previous.id != person.id:
            db.flush()
            organizations.new_home(db, previous)
        person.age_confirmed_at = utcnow()
        person.legacy_account_id = founder.id
        person.founder_checked = True
        person.founder_granted = False
        organizations.ensure_owner(db, founder, person)
        audit.record(db, founder.id, "founder.linked", person.id)
    else:
        customer_auth.link_founder(db, caller.owner_id)  # type: ignore[arg-type]
    db.commit()
    caller.owner_id, caller.age_confirmed = FOUNDER_ACCOUNT_ID, True
    return me(db, settings, caller)


@router.post("/me/age")
def confirm_age(
    value: AgeConfirmation, db: DbSession, settings: SettingsDep, caller: SignedIn
) -> Me:
    """The sign-up age check. A customer who says no reaches nothing; the app signs them
    out. Only a yes is stored, with the minimum it was asked against."""
    if not value.confirmed:
        raise ForbiddenError(f"You must be {settings.customer_min_age} or older to use this.")
    changed = False
    account = db.get(Account, caller.owner_id)
    if caller.person_id and account:
        person = db.get_one(Person, caller.person_id)
        if person.age_confirmed_at is None or (settings.rights and (person.age_minimum or 0) < 18):
            person.age_confirmed_at = utcnow()
            person.age_minimum = settings.customer_min_age
            audit.record(db, account.id, "person.age", person.id)
            if account.principal_id == person.principal_id:
                account.age_confirmed_at = person.age_confirmed_at
                account.age_minimum = person.age_minimum
            changed = True
    elif caller.kind == "customer" and account is not None and account.age_confirmed_at is None:
        account.age_confirmed_at = utcnow()
        account.age_minimum = settings.customer_min_age
        changed = True
    caller.age_confirmed = True
    if changed:
        # Read back under the same transaction-local scope before returning.
        if settings.tenant_rls:
            result = me(db, settings, caller)
            db.commit()
            return result
        db.commit()
    return me(db, settings, caller)


def fresh(caller: Caller) -> bool:
    return caller.auth_time is not None and -10 <= utcnow().timestamp() - caller.auth_time <= 300


def require_fresh_sign_in(caller: SignedIn, db: Session | None = None) -> None:
    """Use the verified authentication time. Refreshing a token does not refresh sign-in."""
    if caller.signin_session is not None:
        raise ForbiddenError("Sign in again.")
    if caller.receipt and db is not None and recent_signin.consume(db, caller.receipt):
        return
    if not fresh(caller):
        if not caller.email:
            raise ForbiddenError("Verify your email address first.", code="verify_email")
        raise ForbiddenError(
            "Sign in again. A recent sign-in must be verified.", code="fresh_sign_in"
        )


def require_recent_login(caller: SignedIn, db: DbSession, request: Request) -> None:
    """The hosted service keeps the login time on its session. Otherwise use the token."""
    if caller.signin_session is None:
        return require_fresh_sign_in(caller, db)
    personal = request.url.path.endswith(("/me", "/privacy"))
    action = "delete" if personal or request.method == "DELETE" else "transfer"
    # Hosted sessions are private to the identity service. Query them before
    # the scoped handler checks out a connection, then release the identity session.
    with closing(LazyDb(request)) as identity:
        signin.fresh(
            identity() if "tenant_scope" in db.info else db,
            caller.signin_session,
            action,
            team=not personal,
            legacy_time=caller.auth_time,
        )


legacy_deletion = APIRouter()
organization_deletion = APIRouter()


class EmailCode(schema.Model):
    action: recent_signin.Action
    otp: SecretStr = Field(min_length=6, max_length=6)


class SignInProof(schema.Model):
    proof: str = Field(repr=False)


@organization_deletion.post("/me/verify")
def verify(
    value: EmailCode, request: Request, caller: SignedIn, settings: SettingsDep
) -> SignInProof:
    if settings.auth_self_hosted or not caller.person_id:
        raise NotFoundError("verification", "")
    if not caller.email:
        raise ForbiddenError("Verify your email address first.", code="verify_email")
    secret = settings.api_write_token
    if not secret:
        raise KeysUnavailableError
    limits = limits_of(request)
    limits.verify_person.take(str(caller.person_id))
    limits.verify_address.take(place_keys.digest(caller.email))
    recent_signin.confirm(settings, caller.email, caller.subject, value.otp.get_secret_value())
    from app.services.identity import principal_id

    principal = principal_id(
        settings.customer_auth_issuer or customer_auth.origin(settings), caller.subject
    )
    return SignInProof(proof=recent_signin.proof(secret, principal, caller.person_id, value.action))


@legacy_deletion.delete("/me", status_code=202, name="delete_me", response_model=dict[str, str])
def legacy_delete_me(
    db: DbSession, caller: SignedIn, request: Request, settings: SettingsDep
) -> dict[str, str] | Response:
    """Schedule the signed-in customer's account deletion."""
    return delete_me(db, caller, request, settings)


@organization_deletion.delete(
    "/me",
    status_code=202,
    responses={409: {"model": schema.DecisionsRequired | Problem}},
    response_model=dict[str, str],
)
def delete_me(
    db: DbSession,
    caller: SignedIn,
    request: Request,
    settings: SettingsDep,
    value: schema.DeletePerson | None = None,
) -> dict[str, str] | Response:
    """Resolve any last-Owner decisions and schedule deletion in one transaction."""
    if caller.kind != "customer" or caller.owner_id == FOUNDER_ACCOUNT_ID:
        raise ForbiddenError("The founder account can't be deleted from here.")
    assert caller.owner_id
    account_id = caller.owner_id
    mail: list[UUID] = []
    if caller.person_id:
        if settings.staff_login:
            from app.services.staff import require_customer

            require_customer(db, caller.person_id)
        plain = value is None and "x-organization" not in request.headers
        personal_only = (
            plain
            and caller.receipt is None
            and caller.signin_session is None
            and not settings.rights
            and not fresh(caller)
        )
        if not personal_only:
            require_recent_login(caller, db, request)
        plan = account_deletion.plan_exit(
            db,
            settings,
            account_id,
            caller.person_id,
            value or schema.DeletePerson(),
            personal_only=personal_only,
        )
        if isinstance(plan, schema.DecisionsRequired):
            db.rollback()
            if plain:
                raise ConflictError(
                    "Open your account on the web to choose a new Owner.",
                    code="ownership_required",
                )
            return JSONResponse(plan.model_dump(mode="json", by_alias=True), status_code=409)
        home, mail = plan
        account_id = home.id
        if caller.signin_session is not None:
            db.execute(text("SELECT auth.end_sessions(:person)"), {"person": caller.person_id})
    if settings.rights and caller.person_id:
        when = account_deletion.register(
            db, account_id, caller.person_id, caller.subject, caller.email
        )
    elif caller.person_id:
        when = account_deletion.request(db, account_id)
    else:
        when = account_deletion.legacy_request(db, account_id)
    db.commit()
    billing.after_deletion(db)
    if mail:
        invite_mail.notify_owners(db, settings, request, mail)
    return {"purgeAfter": when.isoformat()}


@router.get("/places/{scene_id}/keys")
def keys(scene_id: UUID, db: DbSession, caller: SignedIn) -> list[KeyRead]:
    own_place(db, caller, scene_id)
    rows = db.scalars(
        select(PlaceKey).where(PlaceKey.scene_id == scene_id).order_by(PlaceKey.created_at.desc())
    )
    return [KeyRead.model_validate(row) for row in rows]


@router.post("/places/{scene_id}/keys", status_code=201)
def issue_key(scene_id: UUID, value: KeyRequest, db: DbSession, caller: SignedIn) -> IssuedKey:
    if caller.person_id:
        lock_member(db, caller)
    place = own_place(db, caller, scene_id)
    row, key = place_keys.issue(
        db,
        owner_id=place.owner_id,
        scene_id=scene_id,
        label=value.label,
        scopes=value.scopes,
        ttl=timedelta(seconds=value.ttl_s),
    )
    db.commit()
    return IssuedKey(key=key, **KeyRead.model_validate(row).model_dump())


@router.delete("/places/{scene_id}/keys/{key_id}", status_code=204)
def revoke_key(scene_id: UUID, key_id: UUID, db: DbSession, caller: SignedIn) -> None:
    if caller.person_id:
        lock_member(db, caller)
    own_place(db, caller, scene_id)
    if not place_keys.revoke(db, scene_id=scene_id, key_id=key_id):
        raise NotFoundError("key", key_id)
    db.commit()


@router.get("/places/{scene_id}/support")
def support(scene_id: UUID, db: DbSession, caller: SignedIn) -> list[SupportRead]:
    own_place(db, caller, scene_id)
    rows = db.scalars(
        select(SupportGrant)
        .where(SupportGrant.scene_id == scene_id)
        .order_by(SupportGrant.created_at.desc())
    )
    return [SupportRead.model_validate(row) for row in rows]


@router.post("/places/{scene_id}/support", status_code=201)
def allow_support(
    scene_id: UUID, value: SupportRequest, db: DbSession, caller: SignedIn, settings: SettingsDep
) -> SupportRead:
    """The owner's yes for us to open this place, for a few hours or days."""
    if caller.person_id:
        lock_member(db, caller)
    if caller.kind != "customer":
        raise ForbiddenError("Only a customer can let us in.")
    if settings.rights and value.hours not in (24, 72):
        from app.services.errors import InvalidInputError

        raise InvalidInputError("Choose 24 or 72 hours.")
    place = own_place(db, caller, scene_id)
    now = utcnow()
    row = SupportGrant(
        owner_id=place.owner_id,
        scene_id=scene_id,
        reason=value.reason,
        created_at=now,
        expires_at=now + timedelta(hours=value.hours),
    )
    db.add(row)
    db.flush()
    audit.record(db, place.owner_id, "support.granted", row.id)
    db.commit()
    return SupportRead.model_validate(row)


@router.delete("/places/{scene_id}/support/{grant_id}", status_code=204)
def withdraw_support(scene_id: UUID, grant_id: UUID, db: DbSession, caller: SignedIn) -> None:
    if caller.person_id:
        lock_member(db, caller)
    place = own_place(db, caller, scene_id)
    done: CursorResult[Any] = db.execute(
        update(SupportGrant)
        .where(
            SupportGrant.id == grant_id,
            SupportGrant.scene_id == scene_id,
            SupportGrant.revoked_at.is_(None),
        )
        .values(revoked_at=utcnow())
    )  # type: ignore[assignment]
    if not done.rowcount:
        raise NotFoundError("grant", grant_id)
    audit.record(db, place.owner_id, "support.revoked", grant_id)
    db.commit()
