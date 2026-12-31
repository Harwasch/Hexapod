"""Place keys: a bearer for one place and a few scopes, issued by its owner.

Used by the Simulator tool server (place:read, model:propose), by a browser camera join
link (sensor:publish) and by a visitor's own scan (place:view, camera:link). Format:
"wo_pk_" + 43 url-safe characters (256 bits). Only the SHA-256 is stored. A key never
reaches another place, and never a route its scopes don't list (app.api.gate).
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import CursorResult, select, text, update
from sqlalchemy.orm import Session
from starlette.routing import compile_path

from app.models.account import GUEST_ACCOUNT_ID, Account, Membership, Person, PlaceKey
from app.models.agent_run import LIVE_STATUSES, AgentRun
from app.models.base import utcnow
from app.services import audit
from app.services.errors import ForbiddenError, InvalidInputError, UnauthorizedError

PREFIX = "wo_pk_"
DEFAULT_TTL = timedelta(hours=24)
MAX_TTL = timedelta(days=30)
MAX_LIVE_PER_PLACE = 20

#: Names no place: its tools work on the key's own (app/api/v1/mcp.py).
MCP = "/api/v1/mcp"
#: GET and DELETE answer 405, which is how a client learns there is no stream or session.
_MCP = (("POST", MCP), ("GET", MCP), ("DELETE", MCP))
_RUN = "/api/v1/agent/run"
_RUN_PATHS = (("GET", _RUN), ("POST", _RUN + "/save"), ("POST", _RUN + "/beat"))
_SCENE = "/api/v1/scenes/{scene_id}"
_PLACE = "/api/v1/places/{scene_id}"
#: No keyframe pixels (previews, thumbnails, library files): some are held out to judge
#: proposals, and an agent with a place key must never see those. Its frames come from
#: the MCP tools, which serve training frames only.
_READS = (
    "",
    "/snapshot",
    "/lod",
    "/lod/mesh/{level}",
    "/library",
    "/versions",
    "/events",
    "/elements",
    "/sensors",
    "/sensors/{sensor_id}",
    "/sensors/{sensor_id}/calibration",
)
_VIEWS = (
    "/previews/{version}",
    "/thumbnail/{version}",
    "/library/{kind}/{version}/{key}",
    "/chunks",
    "/history",
    "/activity",
    "/scans/{scan_id}/progress",
)
SCOPES: dict[str, tuple[tuple[str, str], ...]] = {
    "place:read": (
        *tuple(("GET", _SCENE + tail) for tail in _READS),
        ("GET", _PLACE + "/scenes"),
        ("GET", _PLACE + "/lod"),
        ("GET", _SCENE + "/agent/versions/{version}/elements/{key}/mesh"),
        *_MCP,
    ),
    "model:propose": (
        # Not the runner's own routes: they take the caller's judge scores on trust.
        *_MCP,
    ),
    # Sensor role only: scenes.room_grant refuses any other role for a place key.
    "sensor:publish": (
        ("POST", _SCENE + "/token"),
        ("POST", _PLACE + "/browser-camera"),
        ("POST", _PLACE + "/browser-camera/{sensor_id}/recordings"),
    ),
    # A person looking at one place, photos included: what a visitor sees of their own scan
    # (services/guest_scans.py). Joins the room as a viewer. Changes nothing.
    "place:view": (
        *tuple(("GET", _SCENE + tail) for tail in (*_READS, *_VIEWS)),
        ("GET", _PLACE + "/scenes"),
        ("GET", _PLACE + "/lod"),
        ("GET", _PLACE + "/browser-camera"),
        ("POST", _SCENE + "/token"),
    ),
    "camera:link": (("POST", _PLACE + "/browser-camera/link"),),
}
_PATTERNS = {
    scope: tuple((m, compile_path(p)[0]) for m, p in routes) for scope, routes in SCOPES.items()
}


@dataclass(frozen=True)
class PlaceGrant:
    key_id: uuid.UUID
    owner_id: uuid.UUID
    scene_id: uuid.UUID
    scopes: tuple[str, ...]
    issued_by: uuid.UUID | None = None


def digest(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def pinned_camera(db: Session) -> tuple[uuid.UUID, datetime, str]:
    child = uuid.uuid4()
    key = PREFIX + secrets.token_urlsafe(32)
    reason, expiry = db.execute(
        text("SELECT * FROM public.teloverse_camera(:child,:digest)"),
        dict(child=child, digest=digest(key)),
    ).one()
    if reason == "full":
        raise InvalidInputError("This place has too many keys. Revoke one first.")
    if reason:
        raise ForbiddenError(reason)
    audit.record(db, db.info["tenant_scope"][0], "key.issued", child)
    return child, expiry, key


def run_key(db: Session, key_id: uuid.UUID, *, retire: bool = False) -> bool:
    return bool(
        db.scalar(
            text("SELECT public.teloverse_run_key(:key,:retire)"), dict(key=key_id, retire=retire)
        )
    )


def issue(
    db: Session,
    *,
    owner_id: uuid.UUID,
    scene_id: uuid.UUID,
    label: str,
    scopes: list[str],
    ttl: timedelta = DEFAULT_TTL,
) -> tuple[PlaceKey, str]:
    unknown = sorted(set(scopes) - SCOPES.keys())
    if not scopes or unknown:
        raise InvalidInputError(f"Unknown scopes: {', '.join(unknown) or 'none given'}")
    if not timedelta(minutes=1) <= ttl <= MAX_TTL:
        raise InvalidInputError("A key lasts between a minute and 30 days.")
    issuer = None
    context = db.info.get("audit")
    service = context is None and audit.enabled(db)
    if context:
        account = db.get_one(Account, owner_id, with_for_update=True, populate_existing=True)
        if account.deleted_at or account.suspended_at:
            raise ForbiddenError("Organization unavailable.")
        if "place:view" in scopes and not account.settings.get("linksAllowed", True):
            raise ForbiddenError("Links disabled.")
        if context["actor_kind"] == "person":
            issuer = context["actor_id"]
        elif context["actor_kind"] == "key" and context["actor_id"]:
            parent = db.get(
                PlaceKey, context["actor_id"], with_for_update=True, populate_existing=True
            )
            if (
                not parent
                or parent.owner_id != owner_id
                or parent.scene_id != scene_id
                or parent.revoked_at
                or parent.expires_at <= utcnow()
                or "camera:link" not in parent.scopes
            ):
                raise ForbiddenError("Key unavailable.")
            issuer, service = parent.issued_by, parent.service_issued
        else:
            service = True
        if issuer:
            role = db.scalar(
                select(Membership.role)
                .join(Person)
                .where(
                    Person.deleted_at.is_(None),
                    Membership.account_id == owner_id,
                    Membership.person_id == issuer,
                )
            )
            if role not in ("owner", "admin", "editor"):
                raise ForbiddenError("Insufficient role.")
    now = utcnow()
    live = db.scalars(
        select(PlaceKey.id).where(
            PlaceKey.scene_id == scene_id,
            PlaceKey.revoked_at.is_(None),
            PlaceKey.expires_at > now,
        )
    ).all()
    if len(live) >= MAX_LIVE_PER_PLACE:
        raise InvalidInputError("This place has too many keys. Revoke one first.")
    key = PREFIX + secrets.token_urlsafe(32)
    row = PlaceKey(
        owner_id=owner_id,
        scene_id=scene_id,
        key_hash=digest(key),
        issued_by=issuer,
        service_issued=service,
        label=label[:80],
        scopes=sorted(set(scopes)),
        created_at=now,
        expires_at=now + ttl,
    )
    db.add(row)
    db.flush()
    audit.record(db, owner_id, "key.issued", row.id)
    return row, key


def authenticate(db: Session, key: str, *, organizations: bool = False) -> PlaceGrant:
    if not key.startswith(PREFIX) or len(key) > 128:
        raise UnauthorizedError("That key is not valid.")
    now = utcnow()
    if organizations:
        active = (
            select(AgentRun.id)
            .where(
                AgentRun.key_id == PlaceKey.id,
                AgentRun.route == "computer",
                AgentRun.status.in_(LIVE_STATUSES),
            )
            .exists()
        )
        issuer_active = (
            select(Membership.person_id)
            .select_from(Membership)
            .join(Person)
            .where(
                Membership.account_id == PlaceKey.owner_id,
                Membership.person_id == PlaceKey.issued_by,
                Membership.role.in_(("owner", "admin", "editor")),
                Person.deleted_at.is_(None),
            )
            .exists()
        )
        result = db.execute(
            select(PlaceKey, Account, active, issuer_active)
            .join(Account, Account.id == PlaceKey.owner_id)
            .where(PlaceKey.key_hash == digest(key))
        ).first()
        if not result:
            raise UnauthorizedError("That key is not valid.")
        row, owner, heartbeat, authorized = result
        if (
            (row.issued_by and not authorized)
            or (not row.issued_by and not row.service_issued and owner.id != GUEST_ACCOUNT_ID)
            or owner.suspended_at
            or owner.deleted_at
            or ("place:view" in row.scopes and not owner.settings.get("linksAllowed", True))
        ):
            raise UnauthorizedError("That key is not valid.")
    else:
        heartbeat = True
        row = db.scalar(select(PlaceKey).where(PlaceKey.key_hash == digest(key)))
    if row is None or row.revoked_at is not None or row.expires_at <= now:
        raise UnauthorizedError("That key is not valid.")
    grant = PlaceGrant(row.id, row.owner_id, row.scene_id, tuple(row.scopes), row.issued_by)
    if not heartbeat:
        return grant
    # A stock client sends no beats. Claude's heartbeat is also its billing clock.
    activity = db.scalar(
        update(AgentRun)
        .where(
            AgentRun.scene_id == row.scene_id,
            AgentRun.key_id == row.id,
            AgentRun.route == "computer",
            AgentRun.status.in_(LIVE_STATUSES),
        )
        .values(heartbeat_at=now)
        .returning(AgentRun.id)
    )
    touch = row.last_used_at is None or now - row.last_used_at > timedelta(minutes=5)
    if touch:
        db.execute(update(PlaceKey).where(PlaceKey.id == row.id).values(last_used_at=now))
    if touch or activity:
        db.commit()
    return grant


def allow(grant: PlaceGrant, method: str, path: str, params: dict[str, object]) -> None:
    """Refuse a route outside the key's scopes, or a path naming another place."""
    if (method, path) in _RUN_PATHS:
        # The handler looks up this exact key id. A hand-issued key has no run.
        return
    if not any(
        m == method and pattern.fullmatch(path)
        for scope in grant.scopes
        for m, pattern in _PATTERNS.get(scope, ())
    ):
        raise ForbiddenError("Outside this key's scopes.")
    if path == MCP:
        return
    place = params.get("scene_id", params.get("place_id"))
    if place is None or str(place) != str(grant.scene_id):
        raise ForbiddenError("This key is for another place.")


def revoke(db: Session, *, scene_id: uuid.UUID, key_id: uuid.UUID | None = None) -> int:
    if key_id and db.info.get("run_key") and db.info["tenant_scope"][1] == scene_id:
        if not run_key(db, key_id, retire=True):
            return 0
        audit.record(db, db.info["tenant_scope"][0], "key.revoked", key_id)
        return 1
    stmt = update(PlaceKey).where(PlaceKey.scene_id == scene_id, PlaceKey.revoked_at.is_(None))
    if key_id is not None:
        stmt = stmt.where(PlaceKey.id == key_id)
    if audit.enabled(db):
        revoked = db.execute(
            stmt.values(revoked_at=utcnow()).returning(PlaceKey.id, PlaceKey.owner_id)
        ).all()
        for key, owner in revoked:
            audit.record(db, owner, "key.revoked", key)
        return len(revoked)
    result: CursorResult[Any] = db.execute(stmt.values(revoked_at=utcnow()))  # type: ignore[assignment]
    return result.rowcount or 0
