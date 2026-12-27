from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import Field, field_validator

from app.schemas.base import CamelModel
from app.schemas.scan_request import CONTROL, EMAIL, NOTES_CONTROL


class ReportCreate(CamelModel):
    """What the /report page sends (apps/web/src/report/form.ts)."""

    place: str = Field(default="", max_length=200)
    reason: str = Field(min_length=1, max_length=2_000)
    email: str | None = Field(default=None, max_length=254)
    #: A field people never see and bots fill in: a report that carries one is answered as if
    #: received, and dropped.
    website: str = Field(default="", max_length=500)

    @field_validator("place")
    @classmethod
    def plain_place(cls, value: str) -> str:
        if CONTROL.search(value):
            raise ValueError("must not contain control characters")
        return value.strip()

    @field_validator("reason")
    @classmethod
    def plain_reason(cls, value: str) -> str:
        if NOTES_CONTROL.search(value):
            raise ValueError("must not contain control characters")
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value

    @field_validator("email")
    @classmethod
    def looks_like_email(cls, value: str | None) -> str | None:
        value = (value or "").strip()
        if not value:
            return None
        if not EMAIL.fullmatch(value) or ".." in value:
            raise ValueError("must be an email address like name@example.com")
        return value


class ReportReceived(CamelModel):
    """The one answer to every accepted report, stored or not: nothing to probe."""

    status: Literal["received"] = "received"


class ReportRead(CamelModel):
    id: uuid.UUID
    created_at: datetime
    place: str
    reason: str
    email: str | None
