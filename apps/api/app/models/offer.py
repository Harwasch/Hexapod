"""First-party offer attribution. No IP addresses, browser fingerprints or full URLs."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, Float, Index, String, Text, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, UUIDPrimaryKeyMixin, utcnow


class OfferAttribution:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )
    offer_slug: Mapped[str] = mapped_column(String(24), nullable=False)
    ref: Mapped[str | None] = mapped_column(String(80), nullable=True)
    price_version: Mapped[str] = mapped_column(String(50), nullable=False)


class OfferView(UUIDPrimaryKeyMixin, OfferAttribution, Base):
    __tablename__ = "offer_views"
    __table_args__ = (Index("ix_offer_views_ref_created", "ref", "created_at"),)


class OfferReservation(UUIDPrimaryKeyMixin, OfferAttribution, Base):
    __tablename__ = "offer_reservations"
    __table_args__ = (Index("ix_offer_reservations_ref_created", "ref", "created_at"),)

    # Deliberately not a foreign key: a blocked/lost view request must not lose the enquiry.
    view_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    email: Mapped[str] = mapped_column(String(254), nullable=False)
    organisation: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    role: Mapped[str] = mapped_column(String(100), nullable=False)
    site_location: Mapped[str] = mapped_column(String(200), nullable=False)
    approx_acres: Mapped[float | None] = mapped_column(Float, nullable=True)
    home_city: Mapped[str | None] = mapped_column(String(120), nullable=True)
    timing: Mapped[str] = mapped_column(String(100), nullable=False)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
