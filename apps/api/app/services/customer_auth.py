"""Customer sign-in: verify Neon Auth (Managed Better Auth) JWTs and map them to accounts.

Neon Auth's JWT plugin signs with EdDSA (Ed25519), sets both `iss` and `aud` to the
origin of the auth URL, and expires tokens after 15 minutes. Its public keys are at
`<auth base URL>/.well-known/jwks.json`.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import urlsplit

import jwt
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.config import Settings
from app.models.account import FOUNDER_ACCOUNT_ID, Account
from app.services.errors import UnauthorizedError
from app.services.identity import principal_id

ALGORITHMS = ["EdDSA", "ES256", "RS256"]


@dataclass(frozen=True)
class Customer:
    account_id: uuid.UUID
    principal: str
    email: str | None
    expires_at: float
    #: Whether the account has passed the sign-up age check (always true for the founder).
    age_confirmed: bool = True


def enabled(settings: Settings) -> bool:
    return bool(settings.customer_auth_base_url)


def origin(settings: Settings) -> str:
    parts = urlsplit(settings.customer_auth_base_url or "")
    return f"{parts.scheme}://{parts.netloc}"


def jwks_url(settings: Settings) -> str:
    return (settings.customer_auth_base_url or "").rstrip("/") + "/.well-known/jwks.json"


@lru_cache(maxsize=4)
def _jwks(url: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(url, lifespan=300, timeout=5)


def looks_like_jwt(token: str) -> bool:
    return token.count(".") == 2 and token.startswith("eyJ")


def claims_of(token: str, settings: Settings) -> dict[str, object]:
    if not enabled(settings) or not token or len(token) > 16_384:
        raise UnauthorizedError("Sign in to continue.")
    issuer = settings.customer_auth_issuer or origin(settings)
    try:
        key = _jwks(jwks_url(settings)).get_signing_key_from_jwt(token)
        claims: dict[str, object] = jwt.decode(
            token,
            key.key,
            algorithms=ALGORITHMS,
            audience=settings.customer_auth_audience or issuer,
            issuer=issuer,
            options={"require": ["exp", "iat", "sub", "iss", "aud"]},
            leeway=10,
        )
    except jwt.PyJWTError as error:
        raise UnauthorizedError("Your sign-in has expired. Sign in again.") from error
    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject or len(subject) > 512:
        raise UnauthorizedError("Your sign-in has expired. Sign in again.")
    if claims.get("banned") is True:
        raise UnauthorizedError("This account is suspended.")
    return claims


def account_for(
    db: Session,
    settings: Settings,
    claims: dict[str, object],
    admit: Callable[[], None] | None = None,
) -> Customer:
    """The account for these verified claims, made on first sight.

    The founder's own sign-in (FOUNDER_PRINCIPAL_ID) is the founder account, so the
    places made before sign-in are theirs. Nobody else ever reaches it.
    """
    principal = principal_id(str(claims["iss"]), str(claims["sub"]))
    raw_email = claims.get("email")
    email = raw_email[:320] if isinstance(raw_email, str) and claims.get("emailVerified") else None
    if settings.founder_principal_id and principal == settings.founder_principal_id:
        account_id, age_confirmed = FOUNDER_ACCOUNT_ID, True
    else:
        known = db.scalar(select(Account.id).where(Account.principal_id == principal))
        if known is None and admit is not None:
            admit()  # sign-up is open: the brakes in services/usage.py
        db.execute(
            insert(Account)
            .values(id=uuid.uuid4(), principal_id=principal, email=email)
            .on_conflict_do_nothing(index_elements=[Account.principal_id])
        )
        row = db.execute(
            select(Account.id, Account.deleted_at, Account.age_confirmed_at).where(
                Account.principal_id == principal
            )
        ).one()
        if row.deleted_at is not None:
            raise UnauthorizedError("This account was deleted.")
        account_id, age_confirmed = row.id, row.age_confirmed_at is not None
    return Customer(
        account_id,
        principal,
        email,
        float(claims["exp"]),  # type: ignore[arg-type]
        age_confirmed,
    )
