"""A place's physics scene: the solids a simulated robot drives among, and its next build.

One row a place, made the first time someone opens its Simulator. `requested_at` is the queue:
set by the reader that found the scene missing or out of date (app/services/sim_scenes.py),
cleared by the worker that built it (app/worker/sim_scene.py).
"""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, Index, LargeBinary, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class SimScene(Base):
    __tablename__ = "sim_scenes"
    __table_args__ = (
        Index(
            "sim_scenes_waiting",
            "requested_at",
            postgresql_where=text("requested_at IS NOT NULL"),
        ),
    )
    scene_id: Mapped[UUID] = mapped_column(
        ForeignKey("scenes.id", ondelete="CASCADE"), primary_key=True
    )
    requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(default=0, server_default="0")
    # The source that could not be converted. Not tried again until the place changes.
    failed: Mapped[str | None] = mapped_column(String(64))
    error: Mapped[str | None] = mapped_column(String(500))
    # What the stored scene was built from: the building's key, and each object's.
    building: Mapped[str | None] = mapped_column(String(64))
    objects: Mapped[dict[str, str]] = mapped_column(JSONB, default=dict, server_default="{}")
    manifest: Mapped[bytes | None] = mapped_column(LargeBinary)  # gzipped JSON
    report: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    built_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
