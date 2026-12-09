from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator

from app.schemas.base import CamelModel
from app.schemas.scan_request import CONTROL, EMAIL, NOTES_CONTROL

OfferSlug = Literal["restoration", "zone-0"]
RefCode = Annotated[str, Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")]


class OfferViewCreate(CamelModel):
    id: uuid.UUID
    offer_slug: Literal["offers", "restoration", "zone-0"]
    ref: RefCode | None = None
    price_version: str = Field(min_length=1, max_length=50, pattern=r"^[A-Za-z0-9_-]+$")


class OfferReservationFields(OfferViewCreate):
    offer_slug: OfferSlug
    view_id: uuid.UUID | None = None
    name: str = Field(min_length=1, max_length=200)
    email: str = Field(min_length=3, max_length=254)
    organisation: str = Field(default="", max_length=200)
    role: str = Field(min_length=1, max_length=100)
    site_location: str = Field(min_length=1, max_length=200)
    approx_acres: float | None = Field(default=None, gt=0, le=1_000_000, allow_inf_nan=False)
    home_city: str | None = Field(default=None, min_length=1, max_length=120)
    timing: str = Field(min_length=1, max_length=100)
    notes: str = Field(default="", max_length=3000)

    @field_validator(
        "name", "email", "organisation", "role", "site_location", "home_city", "timing"
    )
    @classmethod
    def plain_text(cls, value: str | None) -> str | None:
        if value is not None and CONTROL.search(value):
            raise ValueError("must not contain control characters")
        return value

    @field_validator("notes")
    @classmethod
    def plain_notes(cls, value: str) -> str:
        if NOTES_CONTROL.search(value):
            raise ValueError("must not contain control characters")
        return value

    @field_validator("email")
    @classmethod
    def valid_email(cls, value: str) -> str:
        if not EMAIL.fullmatch(value) or ".." in value:
            raise ValueError("must be an email address like name@example.com")
        return value

    @model_validator(mode="after")
    def offer_specific_fields(self) -> OfferReservationFields:
        if self.offer_slug == "restoration" and (self.approx_acres is None or self.home_city):
            raise ValueError("restoration needs acres, not a home city")
        if self.offer_slug == "zone-0" and (not self.home_city or self.approx_acres is not None):
            raise ValueError("Zone 0 needs a home city, not acres")
        return self


class OfferReservationCreate(OfferReservationFields):
    website: str = Field(default="", max_length=500)


class OfferReceived(CamelModel):
    status: Literal["received"] = "received"


class OfferViewRead(OfferViewCreate):
    created_at: datetime


class OfferReservationRead(OfferReservationFields):
    created_at: datetime


class OfferExport(CamelModel):
    reservations: list[OfferReservationRead]
    views: list[OfferViewRead]
    reservation_total: int
    view_total: int
    offset: int
    limit: int
