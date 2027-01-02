"""Customer sign-in: verify Neon Auth (Managed Better Auth) JWTs and map them to accounts.

Neon Auth's JWT plugin signs with EdDSA (Ed25519), sets both `iss` and `aud` to the
origin of the auth URL, and expires tokens after 15 minutes. Its public keys are at
`<auth base URL>/.well-known/jwks.json`.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from threading import Condition
from time import monotonic
from urllib.parse import urlsplit

import jwt
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.config import Settings
from app.models.account import FOUNDER_ACCOUNT_ID, Account
from app.models.capture import Capture
from app.models.scene import Scene
from app.models.site import Site
from app.services.errors import ConflictError, KeysUnavailableError, UnauthorizedError
from app.services.identity import principal_id

log = logging.getLogger(__name__)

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
    return settings.auth_self_hosted or bool(settings.customer_auth_base_url)


def origin(settings: Settings) -> str:
    parts = urlsplit(settings.customer_auth_base_url or "")
    return f"{parts.scheme}://{parts.netloc}"


def jwks_url(settings: Settings) -> str:
    return (settings.customer_auth_base_url or "").rstrip("/") + "/.well-known/jwks.json"


class SigningKeys(jwt.PyJWKClient):
    """One refresh per issuer per process at a time, including misses and failed fetches.

    A refresh that brings no usable key, whatever the reason, is an outage: the keys already
    known stay good for ten minutes, and everyone else is told to try again."""

    def __init__(self, url: str) -> None:
        super().__init__(url, lifespan=300, timeout=5)
        self.lock = Condition()
        self.good: dict[str, jwt.PyJWK] = {}
        self.fetched = float("-inf")
        self.attempt = float("-inf")
        self.offline = False
        self.busy = False

    def lookup(self, kid: str) -> jwt.PyJWK:
        with self.lock:
            now = monotonic()
            stale = kid not in self.good or now - self.fetched >= 300
            mine = stale and not self.busy and now - self.attempt >= 15
            if mine:
                self.busy, self.attempt = True, now
            elif now - self.fetched >= 600:
                # No key is usable, at the start or after a quiet spell, so wait for
                # the fetch in flight. It gives up by itself.
                self.lock.wait_for(lambda: not self.busy, timeout=10)
        if mine:
            self._refresh()
        with self.lock:
            if kid in self.good and monotonic() - self.fetched < 600:
                return self.good[kid]
            # While a refresh runs, an unknown key may be a new one on its way.
            if self.offline or self.busy:
                raise jwt.PyJWKClientConnectionError("Signing keys unavailable")
            raise jwt.PyJWKClientError("Unknown signing key")

    def _refresh(self) -> None:
        keys: dict[str, jwt.PyJWK] = {}
        try:
            keys = {k.key_id: k for k in self.get_signing_keys(refresh=True) if k.key_id}
        except Exception as error:  # a page, other JSON or a reset is an outage too
            log.warning("Signing keys unavailable (%s)", type(error).__name__)
        finally:
            with self.lock:
                if keys:
                    self.good, self.fetched = keys, self.attempt
                self.offline = not keys
                self.busy = False
                self.lock.notify_all()


@lru_cache(maxsize=4)
def _jwks(url: str) -> jwt.PyJWKClient:
    return SigningKeys(url)


def looks_like_jwt(token: str) -> bool:
    return token.count(".") == 2 and token.startswith("eyJ")


def claims_of(token: str, settings: Settings) -> dict[str, object]:
    if not enabled(settings) or not token or len(token) > 16_384:
        raise UnauthorizedError("Sign in to continue.")
    issuer = settings.customer_auth_issuer or origin(settings)
    audience = settings.customer_auth_audience or issuer
    url = jwks_url(settings)
    hosted = False
    try:
        if settings.auth_self_hosted:
            # The unverified issuer is only an index into server configuration.
            entries = settings.auth_issuers
            if (
                not settings.organizations
                or sum(e.hosted for e in entries) != 1
                or len({e.issuer for e in entries}) != len(entries)
            ):
                raise UnauthorizedError("Sign-in is unavailable.")
            hint = jwt.decode(token, options={"verify_signature": False}).get("iss")
            entry = next((e for e in entries if e.issuer == hint), None)
            if not entry:
                raise UnauthorizedError("Unknown issuer.")
            issuer, audience, url, hosted = entry.issuer, entry.audience, entry.jwks, entry.hosted
        source = _jwks(url)
        if settings.auth_self_hosted and isinstance(source, SigningKeys):
            key = source.lookup(jwt.get_unverified_header(token).get("kid", ""))
        else:
            key = source.get_signing_key_from_jwt(token)
        claims: dict[str, object] = jwt.decode(
            token,
            key.key,
            algorithms=ALGORITHMS,
            audience=audience,
            issuer=issuer,
            options={"require": ["exp", "iat", "sub", "iss", "aud"]},
            leeway=10,
        )
    except jwt.PyJWKClientConnectionError as error:
        if settings.auth_self_hosted:
            raise KeysUnavailableError from error
        raise UnauthorizedError("Your sign-in has expired. Sign in again.") from error
    except (jwt.PyJWTError, TypeError, ValueError, OverflowError) as error:
        raise UnauthorizedError("Your sign-in has expired. Sign in again.") from error
    if settings.auth_self_hosted:
        iat, exp = claims.get("iat"), claims.get("exp")
        if (
            type(iat) is not int
            or type(exp) is not int
            or not 0 < exp - iat <= 900
            or (
                hosted
                and (
                    not isinstance(claims.get("sid"), str)
                    or not claims["sid"]
                    or not isinstance(claims.get("email"), str)
                    or type(claims.get("emailVerified")) is not bool
                )
            )
        ):
            raise UnauthorizedError("Invalid sign-in.")
        if not hosted:
            claims.pop("sid", None)
    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject or len(subject) > 512:
        raise UnauthorizedError("Your sign-in has expired. Sign in again.")
    if claims.get("banned") is True:
        raise UnauthorizedError("This account is suspended.")
    return claims


def is_founder(settings: Settings, principal: str, verified_email: str | None) -> bool:
    """`verified_email` is None unless the provider verified it: an unverified sign-up with
    the founder's address is an ordinary new account."""
    if settings.founder_principal_id and principal == settings.founder_principal_id:
        return True
    allowed = {e.strip().lower() for e in (settings.founder_emails or "").split(",") if e.strip()}
    return verified_email is not None and verified_email.strip().lower() in allowed


def account_for(
    db: Session,
    settings: Settings,
    claims: dict[str, object],
    admit: Callable[[], None] | None = None,
) -> Customer:
    """The account for these verified claims, made on first sight.

    The founder's own sign-in (FOUNDER_EMAILS, FOUNDER_PRINCIPAL_ID, or one linked with
    the operator token) is the founder account, so the places made before sign-in are
    theirs. Nobody else ever reaches it.
    """
    principal = principal_id(str(claims["iss"]), str(claims["sub"]))
    raw_email = claims.get("email")
    email = raw_email[:320] if isinstance(raw_email, str) and claims.get("emailVerified") else None
    if is_founder(settings, principal, email):
        account_id, age_confirmed = FOUNDER_ACCOUNT_ID, True
    else:
        from app.models.account import Person
        from app.models.privacy import AccountErasure, ExpiredPrincipal

        retired = (
            select(ExpiredPrincipal.principal_id)
            .where(ExpiredPrincipal.principal_id == principal)
            .exists()
        )
        pending = (
            select(AccountErasure.person_id)
            .join(Person)
            .where(Person.principal_id == principal)
            .exists()
        )
        # A live release client may still present a proof during rollback. Check
        # both markers in the original first lookup, before admitting a new user.
        known, blocked = db.execute(
            select(
                select(Account.id).where(Account.principal_id == principal).scalar_subquery(),
                retired | pending,
            )
        ).one()
        if blocked:
            raise UnauthorizedError("Sign in again.")
        if known is None:
            if admit is not None:
                admit()  # sign-up is open: the brakes in services/usage.py
            db.execute(
                insert(Account)
                .values(id=uuid.uuid4(), principal_id=principal, email=email)
                .on_conflict_do_nothing(index_elements=[Account.principal_id])
            )
            # Now, not with the route's work: the route reads it from its own session.
            db.commit()
        row = db.execute(
            select(Account.id, Account.deleted_at, Account.age_confirmed_at).where(
                Account.principal_id == principal
            )
        ).one()
        if row.deleted_at is not None:
            raise UnauthorizedError("This account was deleted.")
        # The founder's row has a principal once they linked this sign-in (link_founder).
        account_id = row.id
        age_confirmed = account_id == FOUNDER_ACCOUNT_ID or row.age_confirmed_at is not None
    return Customer(
        account_id,
        principal,
        email,
        float(claims["exp"]),  # type: ignore[arg-type]
        age_confirmed,
    )


def link_founder(db: Session, account_id: uuid.UUID) -> None:
    """Make this customer's sign-in the founder account's. The caller has checked that they
    also hold the operator token, which already opens everything the founder owns.

    A later link replaces an earlier one, so a mistyped address is not permanent."""
    if account_id == FOUNDER_ACCOUNT_ID:
        return
    for owned in (Scene, Capture, Site):
        if db.scalar(select(owned.id).where(owned.owner_id == account_id).limit(1)):
            raise ConflictError("This sign-in already has places of its own.")
    from app.services.account_deletion import protected

    account = db.get_one(Account, account_id, with_for_update=True)
    if protected(db, account):
        raise ConflictError("Choose a new Owner or delete the team.", code="shared_organization")
    principal, email = account.principal_id, account.email
    db.delete(account)
    db.flush()  # principal_id is unique: let go of it before the founder takes it
    founder = db.get_one(Account, FOUNDER_ACCOUNT_ID, with_for_update=True)
    founder.principal_id, founder.email = principal, email
