from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import BigInteger, DateTime, ForeignKey, UniqueConstraint
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, UUIDPrimaryKeyMixin


class DrawView(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "draw_views"
    __table_args__ = (UniqueConstraint("scene_id", "idempotency_key"),)

    scene_id: Mapped[UUID] = mapped_column(ForeignKey("scenes.id", ondelete="CASCADE"))
    idempotency_key: Mapped[UUID]
    request: Mapped[dict[str, Any]] = mapped_column(JSONB)
    camera: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(default="queued")
    stage: Mapped[str] = mapped_column(default="queued")
    lease: Mapped[UUID | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deadline: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reserved_micros: Mapped[int] = mapped_column(BigInteger)
    cost_micros: Mapped[int | None] = mapped_column(BigInteger)
    seconds: Mapped[float | None]
    model_version: Mapped[str | None]
    error_code: Mapped[str | None]
    skipped: Mapped[list[dict[str, str]]] = mapped_column(JSONB)
    source_sensor_ids: Mapped[list[UUID]] = mapped_column(ARRAY(PG_UUID), default=list)
    score: Mapped[str | None]
    real_photo_offset_ms: Mapped[int | None] = mapped_column(BigInteger)
