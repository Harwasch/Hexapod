"""Only display data and server-issued references cross the Plan boundary."""

from datetime import datetime
from typing import Literal

from pydantic import Field

from app.schemas.organizations import Model


class Reference(Model):
    id: str
    name: str


class OfferRead(Reference):
    price: str


class Usage(Model):
    storage_bytes: int
    daily_builds: int
    daily_scans: int
    seats: int
    places: int


class BillingRead(Model):
    status: Literal["Trial", "Active", "Past due", "Read only", "Cancelled", "Purchase order"]
    trial_ends: datetime | None = None
    grace_ends: datetime | None = None
    cancel_at: datetime | None = None
    usage: Usage
    warnings: list[str]
    offers: list[OfferRead]
    invoices: list[Reference]
    portal: bool


class OpenBilling(Model):
    type: Literal["checkout", "portal", "invoice"]
    id: str | None = Field(default=None, max_length=128, pattern=r"^[a-zA-Z0-9_-]+$")


class Destination(Model):
    url: str
