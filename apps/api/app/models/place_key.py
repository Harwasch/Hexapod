"""Place keys: one customer credential for one place (stub of the real `place_keys`).

Only the SHA-256 of a key is stored. The real table ships on another branch (migration
0058); this model has the same columns so that one replaces the other at merge.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, Index, String
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, UUIDPrimaryKeyMixin, utcnow


class PlaceKey(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "place_keys"
    __table_args__ = (Index("place_keys_scene", "scene_id"),)
    owner_id: Mapped[UUID] = mapped_column()
    scene_id: Mapped[UUID] = mapped_column(ForeignKey("scenes.id", ondelete="CASCADE"))
    # Hex SHA-256 of the whole key. Never the key itself.
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    scopes: Mapped[list[str]] = mapped_column(ARRAY(String))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
