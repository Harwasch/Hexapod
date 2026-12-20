from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, Index, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, UUIDPrimaryKeyMixin, utcnow


class Scene(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "scenes"
    name: Mapped[str] = mapped_column(String(160))
    capture_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("captures.id", ondelete="SET NULL"), unique=True
    )
    scan_id: Mapped[UUID | None] = mapped_column(unique=True)
    stopped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    phone_owned: Mapped[bool] = mapped_column(default=False)
    quality: Mapped[str | None]
    keep_improving: Mapped[bool] = mapped_column(default=False)
    build_job_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("jobs.id", ondelete="SET NULL", deferrable=True, initially="DEFERRED")
    )
    version: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Sensor(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "scene_sensors"
    scene_id: Mapped[UUID] = mapped_column(ForeignKey("scenes.id", ondelete="CASCADE"), index=True)
    name: Mapped[str]
    kind: Mapped[str]
    simulated: Mapped[bool]
    registered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retired: Mapped[bool] = mapped_column(default=False)
    calibration_version: Mapped[int] = mapped_column(default=0)


class Calibration(Base):
    __tablename__ = "sensor_calibrations"
    sensor_id: Mapped[UUID] = mapped_column(
        ForeignKey("scene_sensors.id", ondelete="CASCADE"), primary_key=True
    )
    version: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB)


class Revision(Base):
    __tablename__ = "scene_versions"
    __table_args__ = (Index("scene_history", "scene_id", "element_id", "effective_at", "version"),)
    scene_id: Mapped[UUID] = mapped_column(
        ForeignKey("scenes.id", ondelete="CASCADE"), primary_key=True
    )
    version: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    effective_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    event_id: Mapped[UUID | None]
    op: Mapped[str]
    element_id: Mapped[str | None]


class Element(Base):
    __tablename__ = "scene_elements"
    scene_id: Mapped[UUID] = mapped_column(
        ForeignKey("scenes.id", ondelete="CASCADE"), primary_key=True
    )
    id: Mapped[str] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    data: Mapped[dict[str, Any]] = mapped_column(JSONB)


class SceneEvent(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "scene_events"
    scene_id: Mapped[UUID] = mapped_column(ForeignKey("scenes.id", ondelete="CASCADE"), index=True)
    time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    kind: Mapped[str]
    sensor_id: Mapped[UUID | None] = mapped_column(ForeignKey("scene_sensors.id"))
    element_refs: Mapped[list[str]] = mapped_column(JSONB)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    version: Mapped[int]
    revises: Mapped[UUID | None] = mapped_column(ForeignKey("scene_events.id"), unique=True)


class ScenePreview(Base):
    __tablename__ = "scene_previews"
    scene_id: Mapped[UUID] = mapped_column(
        ForeignKey("scenes.id", ondelete="CASCADE"), primary_key=True
    )
    version: Mapped[int] = mapped_column(primary_key=True)
    content: Mapped[bytes]
