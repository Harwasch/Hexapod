from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.account import FOUNDER_ACCOUNT_ID
from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import CaptureKind, CaptureStatus, GeorefMethod, ScaleSource, UploadStatus

if TYPE_CHECKING:
    from app.models.job import Job
    from app.models.site import Site


class Capture(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One upload session: a source dataset as it arrived, before anything ran on it.

    A capture is not a site. It becomes one only once a pipeline run has processed and
    registered it, which is why ``site_id`` is nullable and is cleared rather than
    cascaded when a site is deleted.
    """

    __tablename__ = "captures"
    # owner_id's server default is read back on first use, not in the INSERT's RETURNING,
    # so code (and tests) running against a pre-0057 schema can still insert rows.
    __mapper_args__ = {"eager_defaults": False}

    slug: Mapped[str] = mapped_column(String(120), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    #: The account this belongs to (models/account.py). Every customer request is checked
    #: against it. Rows from before sign-in belong to the founder.
    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("accounts.id", ondelete="RESTRICT"),
        index=True,
        server_default=text(f"'{FOUNDER_ACCOUNT_ID}'::uuid"),
    )
    # Attribute an asynchronous browser build without exposing the requester in upload metadata.
    build_person_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("people.id", ondelete="SET NULL"), deferred=True, server_default=text("NULL")
    )
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[CaptureStatus] = mapped_column(
        Enum(CaptureStatus, name="capture_status", values_callable=lambda e: [m.value for m in e]),
        nullable=False,
        default=CaptureStatus.AWAITING_FILES,
    )
    kind: Mapped[CaptureKind] = mapped_column(
        Enum(CaptureKind, name="capture_kind", values_callable=lambda e: [m.value for m in e]),
        nullable=False,
    )

    # Source: what recorded it, and when. Free-form sensor detail (lens, ARKit
    # confidence, drone flight log...) belongs in `metadata`, as it does on Site.
    device: Mapped[str | None] = mapped_column(String(200), nullable=True)
    sensor: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # As with build_person_id, omit this on inserts and reads of historical rows.
    recording_expired_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), deferred=True, server_default=text("NULL")
    )
    captured_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # app.schemas.common.TemporalExtent — a span, because a video or a 4D capture has one.
    temporal_extent: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)

    # Georeference, per the plan's B4: how it was placed, where metric scale came from,
    # and how wrong that could be. Null until a georeference stage has run.
    georef_method: Mapped[GeorefMethod | None] = mapped_column(
        Enum(GeorefMethod, name="georef_method", values_callable=lambda e: [m.value for m in e]),
        nullable=True,
    )
    scale_source: Mapped[ScaleSource | None] = mapped_column(
        Enum(ScaleSource, name="scale_source", values_callable=lambda e: [m.value for m in e]),
        nullable=True,
    )
    uncertainty_m: Mapped[float | None] = mapped_column(Float, nullable=True)

    # app.schemas.capture.CaptureQuality: the quality bar's verdict on the latest finished
    # run -- tier counts, the forecast, capture tips, and the region of interest in the
    # reconstruction's own frame that a Refine trains inside. Null until a run with a
    # `quality` stage has registered.
    quality: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)

    metadata_: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, nullable=False, default=dict
    )
    # app.schemas.common.Attribution / LicenseMetadata / Provenance — the same shapes
    # Site and Asset already store, so a capture's credit survives into the site it becomes.
    attribution: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    license: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    provenance: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)

    site_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sites.id", ondelete="SET NULL"), nullable=True, index=True
    )

    site: Mapped[Site | None] = relationship()
    files: Mapped[list[CaptureFile]] = relationship(
        back_populates="capture", cascade="all, delete-orphan", order_by="CaptureFile.created_at"
    )
    jobs: Mapped[list[Job]] = relationship(
        back_populates="capture", cascade="all, delete-orphan", order_by="Job.created_at"
    )


class CaptureFile(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One uploaded source object, with enough S3 multipart state to resume it.

    Parts are counted, not rowed: a 12 GB video at 8 MiB parts is 1536 parts (A0's
    sizing), and the counts are all a resume needs — A3 presigns in windows and the
    client replays a window rather than consulting per-part rows that would exist only
    to be counted.
    """

    __tablename__ = "capture_files"

    capture_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("captures.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    filename: Mapped[str] = mapped_column(String(500), nullable=False)
    content_type: Mapped[str | None] = mapped_column(String(200), nullable=True)
    bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    checksum: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # Unique: one object in the bucket is one row, which is what makes the console's
    # storage-against-database reconciliation a lookup rather than a guess.
    storage_key: Mapped[str] = mapped_column(String(1024), nullable=False, unique=True, index=True)
    status: Mapped[UploadStatus] = mapped_column(
        Enum(UploadStatus, name="upload_status", values_callable=lambda e: [m.value for m in e]),
        nullable=False,
        default=UploadStatus.NOT_STARTED,
    )
    # The provider's opaque multipart handle, and 1024 rather than 255 because a real
    # provider is what settled the size. MinIO and S3 hand back something short, so every
    # test in this repository passed at 255; R2's are 343 characters, and the first
    # presigned upload against it failed on `value too long for type character
    # varying(255)` -- after the API had already created the row's capture, so the
    # failure arrived as a 500 halfway through a two-call sequence.
    #
    # Sized to match `storage_key` above. It is opaque and provider-defined, so there is
    # no length to be right about, only a length to be beyond: 1024 is three times the
    # longest anyone here has seen and costs nothing in Postgres, where varchar(n) and
    # text are the same storage.
    upload_id: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    # NULL means the multipart predates negotiation and uses the legacy 8 MiB floor.
    part_size: Mapped[int | None] = mapped_column(BigInteger)
    parts_total: Mapped[int | None] = mapped_column(Integer, nullable=True)
    parts_completed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    capture: Mapped[Capture] = relationship(back_populates="files")


class CaptureDevice(Base):
    """Which phone installation began a bundle, for that phone's own history.

    A side table rather than a column, so the capture row and every migration
    test that writes one stay unchanged. Holds a SHA-256, never the header value.
    """

    __tablename__ = "capture_devices"

    capture_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("captures.id", ondelete="CASCADE"), primary_key=True
    )
    device_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)


class BundleSegment(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Finished archive members a phone uploaded while its scan was still recording.

    Keyed by the bundle id (the scan id), because the capture row is only created after
    Stop. One segment is a small USTAR of whole members. The post-scan diff reports its
    members as held and the worker puts them back beside the archive (`members`).
    """

    __tablename__ = "bundle_segments"
    __table_args__ = (
        Index("unused_bundle_segments", "updated_at", postgresql_where=text("NOT promised")),
    )

    bundle_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    device_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    storage_key: Mapped[str] = mapped_column(String(1024), nullable=False, unique=True)
    bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    promised: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    #: [{path, bytes}] in archive order, exactly what the segment holds.
    members: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    status: Mapped[UploadStatus] = mapped_column(
        Enum(UploadStatus, name="upload_status", values_callable=lambda e: [m.value for m in e]),
        nullable=False,
        default=UploadStatus.IN_PROGRESS,
    )
    upload_id: Mapped[str | None] = mapped_column(String(1024), nullable=True)
