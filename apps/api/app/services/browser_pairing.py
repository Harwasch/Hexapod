"""A one-time browser challenge and narrow, revocable place access."""

import hashlib
import hmac
import secrets
from datetime import timedelta
from uuid import UUID

from sqlalchemy import Select, delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.base import utcnow
from app.models.scene import BrowserSession, PhonePlace, Scene
from app.services import place_pairing
from app.services.errors import GoneError, UnauthorizedError

LIFETIME = timedelta(minutes=2)
PREFIX = "hex_browser_"


def digest(kind: str, value: str) -> str:
    return hashlib.sha256(f"hex-browser-{kind}\0{value}".encode()).hexdigest()


def remember(db: Session, device: str, scene: UUID, *, paired: bool) -> None:
    stmt = insert(PhonePlace).values(device_hash=device, scene_id=scene, paired=paired)
    db.execute(
        stmt.on_conflict_do_update(
            index_elements=[PhonePlace.device_hash, PhonePlace.scene_id],
            set_={"paired": PhonePlace.paired | stmt.excluded.paired},
        )
    )


def places(device: str) -> Select[tuple[UUID]]:
    return (
        select(PhonePlace.scene_id)
        .join(Scene)
        .where(PhonePlace.device_hash == device, Scene.phone_owned, Scene.deleted_at.is_(None))
    )


def paired_device(db: Session, device: str | None) -> str:
    if not device or db.scalar(places(device).where(PhonePlace.paired).limit(1)) is None:
        raise UnauthorizedError("Paired phone required")
    return device


def browser_label(agent: str) -> str:
    # A hint for the person confirming, never an identity or arbitrary user-supplied UI text.
    browsers = {"Edg/": "Edge", "Firefox/": "Firefox", "Chrome/": "Chrome", "Safari/": "Safari"}
    platforms = {
        "Android": "Android",
        "iPhone": "iPhone",
        "iPad": "iPad",
        "Macintosh": "Mac",
        "Windows": "Windows",
        "Linux": "Linux",
    }
    name = next((name for key, name in browsers.items() if key in agent), "Browser")
    device = next((name for key, name in platforms.items() if key in agent), None)
    return f"{name} · {device}" if device else name


def issue(db: Session, agent: str) -> tuple[BrowserSession, str, str]:
    now = utcnow()
    db.execute(
        delete(BrowserSession).where(
            BrowserSession.expires_at <= now, BrowserSession.token_hash.is_(None)
        )
    )
    code = place_pairing.new_code()
    secret = secrets.token_urlsafe(32)
    row = BrowserSession(
        label=browser_label(agent),
        code_hash=digest("code", code),
        poll_hash=digest("poll", secret),
        expires_at=now + LIFETIME,
    )
    db.add(row)
    db.flush()
    return row, code, secret


def pending(db: Session, code: str) -> BrowserSession:
    key = digest("code", place_pairing.normalize(code))
    row = db.scalar(
        select(BrowserSession)
        .where(BrowserSession.code_hash == key)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if (
        not hmac.compare_digest((row.code_hash if row else None) or "0" * 64, key)
        or row is None
        or row.expires_at <= utcnow()
        or row.device_hash is not None
    ):
        raise GoneError("Pairing unavailable")
    return row


def collect(db: Session, secret: str) -> str | None:
    key = digest("poll", secret)
    row = db.scalar(
        select(BrowserSession)
        .where(BrowserSession.poll_hash == key)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if (
        not hmac.compare_digest((row.poll_hash if row else None) or "0" * 64, key)
        or row is None
        or row.expires_at <= utcnow()
        or row.issued_at is not None
    ):
        raise GoneError("Pairing unavailable")
    if not row.device_hash:
        return None
    paired_device(db, row.device_hash)
    token = PREFIX + secrets.token_urlsafe(32)
    row.token_hash = digest("token", token)
    row.issued_at = utcnow()
    row.poll_hash = row.code_hash = None
    return token


def authenticate(db: Session, bearer: str) -> str:
    key = digest("token", bearer)
    row = db.scalar(select(BrowserSession).where(BrowserSession.token_hash == key))
    if not hmac.compare_digest((row.token_hash if row else None) or "0" * 64, key) or row is None:
        raise UnauthorizedError("Browser unavailable")
    return paired_device(db, row.device_hash)
