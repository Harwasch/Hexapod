"""Confirm an email sign-in and attest to its time for account actions."""

import hashlib
import hmac
import json
import secrets
import time
from contextlib import closing
from dataclasses import dataclass
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import Settings
from app.services.errors import ForbiddenError, InvalidInputError, KeysUnavailableError
from app.services.ratelimit import RateLimited, limits_of

MAX_RESPONSE = 64 * 1024


def now() -> int:
    return int(time.time())


Action = Literal["new_team", "transfer", "delete_team", "member_change", "delete_account"]


@dataclass(frozen=True)
class Receipt:
    digest: bytes
    expires: int


def _sign(secret: str, principal: str, person: UUID, action: str, payload: str) -> str:
    key = hmac.digest(secret.encode(), b"account recent sign-in", "sha256")
    tag = hmac.digest(key, f"{person}:{action}:{payload}:{principal}".encode(), "sha256")
    return f"{payload}.{tag.hex()}"


def proof(secret: str, principal: str, person: UUID, action: Action) -> str:
    return _sign(secret, principal, person, action, f"{now()}.r1.{secrets.token_hex(16)}")


def verified(settings: Settings, principal: str, person: UUID, request: Request) -> Receipt | None:
    secret = settings.api_write_token
    if not settings.organizations or settings.auth_self_hosted or not secret:
        return None
    header = request.headers.get("x-sign-in-proof", "")
    if not header:
        return None
    limits_of(request).proof_person.take(str(person))
    if not header.isascii() or len(header) > 128:
        return None
    path = request.url.path.removeprefix("/api/v1")
    action = {
        ("POST", "/organizations"): "new_team",
        ("POST", "/organization/transfer"): "transfer",
        ("DELETE", "/organization"): "delete_team",
        ("DELETE", "/me"): "delete_account",
        ("POST", "/privacy"): "delete_account",
        ("POST", "/organization/leave"): "member_change",
    }.get((request.method, path))
    if path.startswith("/memberships/") and request.method in {"PATCH", "DELETE"}:
        action = "member_change"
    stamp = header.partition(".")[0]
    if not action or not stamp.isdigit() or not 0 <= now() - int(stamp) < 300:
        return None
    expected = _sign(secret, principal, person, action, header.rpartition(".")[0])
    if not hmac.compare_digest(header, expected):
        return None
    return Receipt(hashlib.sha256(header.encode()).digest(), int(stamp) + 300)


def consume(db: Session, receipt: Receipt) -> bool:
    return (
        db.scalar(
            text("""
        INSERT INTO public.spent_signins (digest, expires_at)
        SELECT :digest, to_timestamp(:expires) WHERE clock_timestamp() < to_timestamp(:expires)
        ON CONFLICT DO NOTHING RETURNING 1
    """),
            {"digest": receipt.digest, "expires": receipt.expires},
        )
        is not None
    )


def confirm(settings: Settings, email: str, subject: str, otp: str) -> None:
    base = urlsplit(settings.customer_auth_base_url or "")
    web = urlsplit(settings.public_web_base)
    if settings.auth_self_hosted or not base.hostname or not web.netloc:
        raise KeysUnavailableError
    connection: type[HTTPConnection]
    if base.scheme == "https":
        connection = HTTPSConnection
    elif base.scheme == "http" and base.hostname in {"127.0.0.1", "localhost", "::1"}:
        connection = HTTPConnection
    else:
        raise KeysUnavailableError
    headers = {"Origin": f"{web.scheme}://{web.netloc}", "Content-Type": "application/json"}
    path = base.path.rstrip("/")
    cookies = []
    try:
        with closing(connection(base.hostname, base.port, timeout=4)) as client:
            client.set_debuglevel(0)
            client.request(
                "POST",
                path + "/sign-in/email-otp",
                json.dumps({"email": email, "otp": otp}),
                headers,
            )
            with client.getresponse() as response:
                if response.status == 429:
                    raise RateLimited(60)
                if response.status == 400:
                    raise InvalidInputError("Try another code.")
                if response.status == 200:
                    cookies = [
                        v.split(";", 1)[0] for v in response.headers.get_all("Set-Cookie", [])
                    ]
                raw = response.read(MAX_RESPONSE + 1)
                if len(raw) > MAX_RESPONSE:
                    raise KeysUnavailableError
                result = json.loads(raw)
                if not isinstance(result, dict):
                    raise KeysUnavailableError
                if response.status == 403 and result.get("code") == "TOO_MANY_ATTEMPTS":
                    raise ForbiddenError("Request a new code.", code="too_many_attempts")
                if response.status != 200:
                    raise KeysUnavailableError
                user = result.get("user")
                if not isinstance(user, dict) or user.get("id") != subject:
                    raise ForbiddenError("Sign in again.", code="account_changed")
    except InvalidInputError:
        raise
    except (HTTPException, OSError, ValueError, RecursionError):
        raise KeysUnavailableError from None
    finally:
        if cookies:
            try:
                with closing(connection(base.hostname, base.port, timeout=3)) as client:
                    client.set_debuglevel(0)
                    client.request(
                        "POST", path + "/sign-out", "{}", headers | {"Cookie": "; ".join(cookies)}
                    )
                    client.getresponse().close()
            except (HTTPException, OSError, ValueError):
                pass


def expire(db: Session) -> None:
    db.execute(text("SELECT public.expire_spent_signins()"))
