from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from geoalchemy2 import Geography
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    false,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.account import FOUNDER_ACCOUNT_ID
from app.models.base import Base, UUIDPrimaryKeyMixin, utcnow


class Scene(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "scenes"
    __table_args__ = (Index("places_nearby", "centre", postgresql_using="gist"),)
    name: Mapped[str] = mapped_column(String(160))
    #: The account this belongs to (models/account.py). Every customer request is checked
    #: against it. Rows from before sign-in belong to the founder.
    owner_id: Mapped[UUID] = mapped_column(
        ForeignKey("accounts.id", ondelete="RESTRICT"),
        index=True,
        server_default=text(f"'{FOUNDER_ACCOUNT_ID}'::uuid"),
    )
    phone_owned: Mapped[bool] = mapped_column(default=False)
    # Off until the person says yes (legal requirement B1; agent_consents keeps the record).
    agent_enabled: Mapped[bool] = mapped_column(server_default=false())
    keep_improving: Mapped[bool] = mapped_column(default=False)
    centre: Mapped[Any | None] = mapped_column(Geography("POINT", srid=4326, spatial_index=False))
    version: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # Soft deletion. Hidden everywhere, restorable for RETENTION, then purged.
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Pre-0043 visit columns. Older Fly machines still write them during the
    # rollout (ADR 0024), so the schema keeps them. Declared here only so the
    # model matches the migrations. New code reads and writes `scene_scans`.
    legacy_scan_id: Mapped[UUID | None] = mapped_column("scan_id", unique=True, deferred=True)
    legacy_capture_id: Mapped[UUID | None] = mapped_column(
        "capture_id", ForeignKey("captures.id", ondelete="SET NULL"), unique=True, deferred=True
    )
    legacy_stopped_at: Mapped[datetime | None] = mapped_column(
        "stopped_at", DateTime(timezone=True), deferred=True
    )
    legacy_quality: Mapped[str | None] = mapped_column("quality", String, deferred=True)
    legacy_build_job_id: Mapped[UUID | None] = mapped_column(
        "build_job_id",
        ForeignKey("jobs.id", ondelete="SET NULL", deferrable=True, initially="DEFERRED"),
        deferred=True,
    )


class SceneScan(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "scene_scans"
    __table_args__ = (
        Index("place_timeline", "scene_id", "started_at"),
        Index("scene_scans_group", "scene_id", "scene_group"),
    )
    scene_id: Mapped[UUID] = mapped_column(ForeignKey("scenes.id", ondelete="CASCADE"))
    sensor_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("scene_sensors.id", ondelete="SET NULL"), unique=True
    )
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    stopped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    anonymous: Mapped[bool] = mapped_column(default=False)
    pose: Mapped[list[float]] = mapped_column(JSONB, default=lambda: [0, 0, 0, 0, 0, 0, 1])
    result: Mapped[str] = mapped_column(default="new")
    method: Mapped[str] = mapped_column(default="origin")
    seed: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    residuals: Mapped[dict[str, float]] = mapped_column(JSONB, default=dict)
    quality: Mapped[Literal["fast", "high", "max", "auto"] | None]
    capture_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("captures.id", ondelete="SET NULL"), unique=True
    )
    build_job_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("jobs.id", ondelete="SET NULL", deferrable=True, initially="DEFERRED")
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    upgrade_quality: Mapped[Literal["high", "max"] | None]
    upgrade_job_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("jobs.id", ondelete="SET NULL", deferrable=True, initially="DEFERRED"),
        unique=True,
        index=True,
    )
    # SHA-256 of the phone's X-Hex-Phone-Instance. Never the value itself.
    device_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    # The phone named an existing place. Not a new room for the daily budget.
    joined: Mapped[bool] = mapped_column(default=False)
    # The phone's own count of its bundle upload, 0-1 (POST .../upload-progress).
    upload_fraction: Mapped[float | None]
    upload_confirmed_bytes: Mapped[int | None] = mapped_column(BigInteger)
    upload_bytes_per_second: Mapped[float | None]
    upload_reported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The newest Make it better run (photo-mesh with overrides) and which option it was.
    improve_option: Mapped[Literal["detail", "texture", "area"] | None]
    improve_job_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("jobs.id", ondelete="SET NULL", deferrable=True, initially="DEFERRED"),
        unique=True,
        index=True,
    )
    # One place, many scenes (app/services/place_graph.py). A scene is a connected group
    # of scans; `placement` says how this scan's pose in the place frame is known.
    scene_group: Mapped[UUID | None] = mapped_column()
    placement: Mapped[Literal["locked", "relocalized", "hand", "approximate"]] = mapped_column(
        String, default="locked"
    )
    uncertainty_m: Mapped[float | None] = mapped_column()
    uncertainty_deg: Mapped[float | None] = mapped_column()
    latitude: Mapped[float | None] = mapped_column()
    longitude: Mapped[float | None] = mapped_column()
    location_accuracy_m: Mapped[float | None] = mapped_column()
    heading_deg: Mapped[float | None] = mapped_column()
    heading_accuracy_deg: Mapped[float | None] = mapped_column()
    ar_session_id: Mapped[str | None] = mapped_column(String(64))
    previous_scan_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("scene_scans.id", ondelete="SET NULL")
    )
    relocalized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    realigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    walked_m: Mapped[float | None] = mapped_column()
    tracking_resets: Mapped[int | None] = mapped_column()


class Sensor(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "scene_sensors"
    __table_args__ = (
        Index(
            "tapo_active_slot",
            "scene_id",
            "bridge_slot",
            unique=True,
            postgresql_where=text("NOT retired AND bridge_slot IS NOT NULL"),
        ),
    )
    bridge_slot: Mapped[int | None] = mapped_column()
    scene_id: Mapped[UUID] = mapped_column(ForeignKey("scenes.id", ondelete="CASCADE"), index=True)
    name: Mapped[str]
    kind: Mapped[str]
    simulated: Mapped[bool]
    registered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retired: Mapped[bool] = mapped_column(default=False)
    calibration_version: Mapped[int] = mapped_column(default=0)
    device_hash: Mapped[str | None] = mapped_column(String(64))


class SensorPresence(Base):
    """A stretch of time a camera was in its room (app/services/presence.py)."""

    __tablename__ = "sensor_presence"
    sensor_id: Mapped[UUID] = mapped_column(
        ForeignKey("scene_sensors.id", ondelete="CASCADE"), primary_key=True
    )
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    ended_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class SceneAlert(UUIDPrimaryKeyMixin, Base):
    """Something the owner wants marked every time a camera sees it, in their words."""

    __tablename__ = "scene_alerts"
    scene_id: Mapped[UUID] = mapped_column(ForeignKey("scenes.id", ondelete="CASCADE"), index=True)
    text: Mapped[str] = mapped_column(String(120))
    notify: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AlertChecks(Base):
    """How many times a place's cameras were checked on one UTC day, for the daily cap."""

    __tablename__ = "alert_checks"
    scene_id: Mapped[UUID] = mapped_column(
        ForeignKey("scenes.id", ondelete="CASCADE"), primary_key=True
    )
    day: Mapped[date] = mapped_column(primary_key=True)
    checks: Mapped[int]


class AlertSpend(Base):
    """What all alert checks cost on one UTC day (app/services/alert_spend.py)."""

    __tablename__ = "alert_spend"
    day: Mapped[date] = mapped_column(primary_key=True)
    #: Millionths of a dollar, including what running checks have set aside.
    micros: Mapped[int] = mapped_column(BigInteger)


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
    # Empty when `object_key` is set: the bytes are that object (app/services/blob_store.py).
    content: Mapped[bytes]
    object_key: Mapped[str | None] = mapped_column(Text)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)


class PlacePairing(UUIDPrimaryKeyMixin, Base):
    """A short-lived, single-use code for a phone or bridge to join a place.

    Only a SHA-256 of the code is stored. The code itself is returned once, to
    the operator who asked for it, and never logged or echoed again.
    """

    __tablename__ = "place_pairings"
    __table_args__ = (CheckConstraint("kind IN ('phone', 'bridge')", name="place_pairings_kind"),)
    kind: Mapped[str] = mapped_column(String(6), server_default="phone")
    request_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    requester_hash: Mapped[str | None] = mapped_column(String(64))
    computer: Mapped[str | None] = mapped_column(String(64))
    word: Mapped[str | None] = mapped_column(String(24))
    scene_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("scenes.id", ondelete="CASCADE"), index=True
    )
    code_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    redeemed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # SHA-256 of the redeeming phone's X-Hex-Phone-Instance, never the value.
    device_hash: Mapped[str | None] = mapped_column(String(64))


class TapoBridge(Base):
    __tablename__ = "tapo_bridges"
    scene_id: Mapped[UUID] = mapped_column(
        ForeignKey("scenes.id", ondelete="CASCADE"), primary_key=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)


class PhonePlace(Base):
    """Only operator pairing or creating a new place grants visibility. Joining by ID never does."""

    __tablename__ = "phone_places"
    device_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    scene_id: Mapped[UUID] = mapped_column(
        ForeignKey("scenes.id", ondelete="CASCADE"), primary_key=True
    )
    paired: Mapped[bool]


class BrowserSession(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "browser_sessions"
    code_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    poll_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    device_hash: Mapped[str | None] = mapped_column(String(64))
    token_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    label: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PlaceLink(UUIDPrimaryKeyMixin, Base):
    """A measured relation between two scans of one place: a's scan frame to b's."""

    __tablename__ = "place_links"
    __table_args__ = (Index("place_links_place", "scene_id"),)
    scene_id: Mapped[UUID] = mapped_column(ForeignKey("scenes.id", ondelete="CASCADE"))
    a_scan_id: Mapped[UUID] = mapped_column(ForeignKey("scene_scans.id", ondelete="CASCADE"))
    b_scan_id: Mapped[UUID] = mapped_column(ForeignKey("scene_scans.id", ondelete="CASCADE"))
    kind: Mapped[Literal["vision", "start", "relocalized"]] = mapped_column(String)
    transform: Mapped[list[float]] = mapped_column(JSONB)
    sigma_m: Mapped[float]
    sigma_deg: Mapped[float]
    stats: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    batch_id: Mapped[UUID | None] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    removed_reason: Mapped[str | None]


class ScenePlacement(UUIDPrimaryKeyMixin, Base):
    """One scan's placement before and after one change. A batch undoes as a whole."""

    __tablename__ = "scene_placements"
    __table_args__ = (
        Index("scene_placements_batch", "scene_id", "batch_id"),
        Index("scene_placements_scan", "scan_id", "created_at"),
    )
    scene_id: Mapped[UUID] = mapped_column(ForeignKey("scenes.id", ondelete="CASCADE"))
    batch_id: Mapped[UUID]
    scan_id: Mapped[UUID] = mapped_column(ForeignKey("scene_scans.id", ondelete="CASCADE"))
    reason: Mapped[str]
    before: Mapped[dict[str, Any]] = mapped_column(JSONB)
    after: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    undone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SceneNudge(UUIDPrimaryKeyMixin, Base):
    """A person's placement of a scene that no measurement ties to the place yet."""

    __tablename__ = "scene_nudges"
    __table_args__ = (Index("scene_nudges_group", "scene_id", "scene_group"),)
    scene_id: Mapped[UUID] = mapped_column(ForeignKey("scenes.id", ondelete="CASCADE"))
    scene_group: Mapped[UUID]
    anchor_scan_id: Mapped[UUID] = mapped_column(ForeignKey("scene_scans.id", ondelete="CASCADE"))
    pose: Mapped[list[float]] = mapped_column(JSONB)
    sigma_m: Mapped[float]
    sigma_deg: Mapped[float]
    batch_id: Mapped[UUID]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    undone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PlacementAttempts(Base):
    __tablename__ = "placement_attempts"
    sensor_id: Mapped[UUID] = mapped_column(
        ForeignKey("scene_sensors.id", ondelete="CASCADE"), primary_key=True
    )
    attempts: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)


class PhotoPose(Base):
    """Frame time is relative to the archive, device time to the phone clock."""

    __tablename__ = "photo_poses"
    job_id: Mapped[UUID] = mapped_column(
        ForeignKey("jobs.id", ondelete="CASCADE"), primary_key=True
    )
    capture_id: Mapped[UUID] = mapped_column(
        ForeignKey("captures.id", ondelete="CASCADE"), primary_key=True
    )
    frame_us: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    frame_index: Mapped[int]
    device_ms: Mapped[int | None] = mapped_column(BigInteger)
    element_id: Mapped[str | None]
    first: Mapped[bool]
    status: Mapped[str]
    pose: Mapped[list[float] | None] = mapped_column(JSONB(none_as_null=True))
    lens: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    # Scale and rigid difference on solved frames for a later full-resolution pass.
    delta: Mapped[list[float] | None] = mapped_column(JSONB(none_as_null=True))
