"""Place keys, until the real ones land (`app.api.deps.require_place_key`, another branch).

The interface is the real one's: `require_place_key(*scopes)` is a FastAPI dependency
that answers a `PlaceGrant(owner_id, scene_id, scopes, key_id)`. At merge the MCP route
imports the real dependency instead and this module is deleted.

- A key is `wo_pk_` and 43 URL-safe characters (32 random bytes). Only its SHA-256 is
  stored, so the database lookup is by digest: timing reveals at most a digest prefix,
  never the key, and the digest is compared again with `hmac.compare_digest`.
- 401 for a malformed, unknown, expired or revoked key; 403 for a missing scope or for
  a `scene_id` path parameter that is not the key's place.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import DbSession
from app.models.base import utcnow
from app.models.place_key import PlaceKey
from app.services.errors import ForbiddenError, UnauthorizedError

PREFIX = "wo_pk_"
_FORMAT = re.compile(r"wo_pk_[A-Za-z0-9_-]{43}")
Scope = Literal["place:read", "model:propose"]
SCOPES: frozenset[str] = frozenset({"place:read", "model:propose"})
#: last_used_at is a hint for the owner, not an audit log: one write a minute at most.
_TOUCH = timedelta(minutes=1)

place_key_scheme = HTTPBearer(
    auto_error=False,
    scheme_name="placeKey",
    description="A place key (`wo_pk_...`): one place, scopes place:read and model:propose.",
)


@dataclass(frozen=True)
class PlaceGrant:
    owner_id: UUID
    scene_id: UUID
    scopes: frozenset[str]
    key_id: UUID


def digest(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def issue(
    db: Session,
    *,
    owner_id: UUID,
    scene_id: UUID,
    scopes: Iterable[str],
    expires_at: datetime | None = None,
) -> tuple[str, PlaceKey]:
    """Mint a key. The caller commits and shows the key once; it cannot be read back."""
    wanted = sorted(set(scopes))
    if not wanted or not set(wanted) <= SCOPES:
        raise ValueError("unknown place key scope")
    key = PREFIX + secrets.token_urlsafe(32)
    row = PlaceKey(
        owner_id=owner_id,
        scene_id=scene_id,
        key_hash=digest(key),
        scopes=wanted,
        expires_at=expires_at,
        created_at=utcnow(),
    )
    db.add(row)
    db.flush()
    return key, row


def authenticate(db: Session, supplied: str) -> PlaceGrant:
    if not _FORMAT.fullmatch(supplied):
        raise UnauthorizedError("Send a place key: Authorization: Bearer wo_pk_...")
    hashed = digest(supplied)
    row = db.scalar(select(PlaceKey).where(PlaceKey.key_hash == hashed))
    if row is None or not hmac.compare_digest(row.key_hash.encode(), hashed.encode()):
        raise UnauthorizedError("Unknown place key", code="place_key_unknown")
    now = utcnow()
    if row.revoked_at is not None:
        raise UnauthorizedError("This place key was revoked", code="place_key_revoked")
    if row.expires_at is not None and row.expires_at <= now:
        raise UnauthorizedError("This place key expired", code="place_key_expired")
    if row.last_used_at is None or now - row.last_used_at >= _TOUCH:
        row.last_used_at = now
        db.commit()
    return PlaceGrant(
        owner_id=row.owner_id,
        scene_id=row.scene_id,
        scopes=frozenset(row.scopes),
        key_id=row.id,
    )


def require_place_key(*scopes: Scope) -> Callable[..., PlaceGrant]:
    def dependency(
        request: Request,
        db: DbSession,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(place_key_scheme)],
    ) -> PlaceGrant:
        grant = authenticate(db, credentials.credentials if credentials else "")
        missing = set(scopes) - grant.scopes
        if missing:
            raise ForbiddenError("This place key lacks " + ", ".join(sorted(missing)))
        place = request.path_params.get("scene_id")
        if place is not None and str(place) != str(grant.scene_id):
            raise ForbiddenError("This place key is for another place")
        request.state.api_credential = "place"
        return grant

    return dependency
