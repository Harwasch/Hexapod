"""Phone installation identity from X-Hex-Phone-Instance.

The phone keeps a random UUID per API origin in its Keychain. The API stores
only a salted SHA-256 of it, never echoes it in a response and never logs it
(Sentry events have the header redacted, see app/observability.py). A sensor
is one device. Each scan is one session of that device.
"""

import hashlib
from uuid import UUID

from fastapi import Request

from app.models.scene import SceneScan
from app.services.errors import InvalidInputError, NotFoundError

HEADER = "X-Hex-Phone-Instance"


def device_hash(request: Request) -> str | None:
    value = request.headers.get(HEADER)
    if not value:
        return None
    try:
        instance = UUID(value.strip())
    except ValueError:
        # Never include the supplied value in the error.
        raise InvalidInputError(f"{HEADER} must be a UUID") from None
    return hashlib.sha256(b"hex-phone-instance\0" + str(instance).encode()).hexdigest()


def device_id(place: UUID, digest: str) -> str:
    """A per-place opaque label for one device, safe to show to a viewer."""
    return hashlib.sha256(f"{place}:{digest}".encode()).hexdigest()[:16]


def check_scan(request: Request, scan: SceneScan) -> None:
    """A shared phone credential cannot act as a different bound sensor."""
    if (
        request.state.api_credential == "phone"
        and scan.device_hash is not None
        and scan.device_hash != device_hash(request)
    ):
        raise NotFoundError("scan", scan.id)
