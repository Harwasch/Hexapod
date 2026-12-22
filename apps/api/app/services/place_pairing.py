"""Single-use place codes for phones and bridges.

The operator asks for a code for one place. The laptop draws it as a QR code
(`hex://pair?code=...`) and as text. A phone that scans or types it redeems it
with its phone key and installation header and learns the place id, which it
then names on `POST /places/phone` like any revisit ("Scan here").

Phone codes are random, eight characters from a 32-letter alphabet (40 bits), valid
for ten minutes and good for one redemption. A new code for a place retires the
place's earlier unused phone codes. Only a SHA-256 of a code is stored; the code is in
no URL the API serves, so it never reaches an access log, and error messages
never repeat it. Redemption is rate limited per client (`ratelimit.PAIRING`).
"""

import hashlib
import secrets
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

import segno
from sqlalchemy import delete, update
from sqlalchemy.orm import Session

from app.models.base import utcnow
from app.models.scene import PlacePairing, Scene
from app.services.errors import ConflictError, InvalidInputError, NotFoundError

LIFETIME = timedelta(minutes=10)
LENGTH = 8
#: Crockford base 32: no I, L, O or U, so a typed code survives look-alikes.
ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_TYPOS = str.maketrans({"O": "0", "I": "1", "L": "1"})
SCHEME = "hex://pair?code="


def normalize(code: str) -> str:
    """Upper case without separators, with look-alike letters read as digits."""
    value = "".join(code.split()).replace("-", "").upper().translate(_TYPOS)
    if len(value) != LENGTH or any(c not in ALPHABET for c in value):
        # Never include the supplied value in the error.
        raise InvalidInputError("Pairing code must be 8 letters or digits")
    return value


def digest(code: str) -> str:
    return hashlib.sha256(b"hex-place-pairing\0" + normalize(code).encode()).hexdigest()


def display(code: str) -> str:
    return code[:4] + "-" + code[4:]


def qr(link: str) -> str:
    """The link as an inline SVG, black on white, with a viewBox so CSS sizes it."""
    return str(
        segno.make(link, error="m").svg_inline(
            border=2, dark="#000000", light="#ffffff", svgclass="qr-code", omitsize=True
        )
    )


def new_code() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(LENGTH))


def check_place(place: Scene) -> None:
    # The phone key reaches only phone-owned places (scan_build.authorize).
    # Pairing never widens that: an operator place stays operator-only.
    if place.deleted_at is not None:
        raise NotFoundError("scene", place.id)
    if not place.phone_owned:
        raise ConflictError("Only a phone place can pair a phone", code="place_not_phone")


Kind = Literal["phone", "bridge"]


def cancel(db: Session, scene_id: UUID, kind: Kind) -> None:
    db.execute(
        delete(PlacePairing).where(
            PlacePairing.scene_id == scene_id,
            PlacePairing.kind == kind,
            PlacePairing.redeemed_at.is_(None),
        )
    )


def replace(
    db: Session, scene_id: UUID, kind: Kind, code_hash: str, now: datetime, lifetime: timedelta
) -> datetime:
    """The caller holds the place lock. Replace only this kind's unused codes."""
    cancel(db, scene_id, kind)
    db.execute(
        delete(PlacePairing).where(
            PlacePairing.kind == kind, PlacePairing.expires_at < now - lifetime
        )
    )
    expires = now + lifetime
    db.add(PlacePairing(scene_id=scene_id, kind=kind, code_hash=code_hash, expires_at=expires))
    db.flush()
    return expires


def spend(
    db: Session, kind: Kind, code_hash: str, now: datetime, device: str | None = None
) -> UUID | None:
    # UPDATE locks the matching row and rechecks the predicates after a concurrent spend.
    return db.scalar(
        update(PlacePairing)
        .where(
            PlacePairing.kind == kind,
            PlacePairing.code_hash == code_hash,
            PlacePairing.redeemed_at.is_(None),
            PlacePairing.expires_at > now,
        )
        .values(redeemed_at=now, device_hash=device)
        .returning(PlacePairing.scene_id)
    )


def issue(db: Session, place: Scene, now: datetime | None = None) -> tuple[str, datetime]:
    """A fresh phone code for `place`. Earlier unused phone codes stop working."""
    check_place(place)
    code = new_code()
    expires = replace(db, place.id, "phone", digest(code), now or utcnow(), LIFETIME)
    return code, expires


def redeem(db: Session, code: str, device: str | None, now: datetime | None = None) -> UUID:
    """Spend a phone code once. Unknown, used and expired codes look alike."""
    if device is None:
        raise InvalidInputError("X-Hex-Phone-Instance is required to pair")
    place = spend(db, "phone", digest(code), now or utcnow(), device)
    if place is None:
        raise NotFoundError("pairing", "code")
    return place
