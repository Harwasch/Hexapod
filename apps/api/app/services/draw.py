"""Draw reservations, calibrated targets and the live worker state machine."""

import base64
import io
from datetime import datetime, timedelta
from decimal import ROUND_CEILING, Decimal
from uuid import UUID

from PIL import Image
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session

from app.config import Settings
from app.models.base import utcnow
from app.models.draw import DrawView
from app.models.scene import Calibration, Sensor
from app.schemas import draw as s
from app.schemas.scene import CalibrationCreate
from app.services import blob_store
from app.services.errors import ConflictError, InvalidInputError
from app.storage import ObjectStorage

CENT = 10_000
USD = 1_000_000
ACTIVE = ("queued", "collecting", "drawing")


def pinhole(calibration: Calibration) -> s.DrawCamera | None:
    """Same rays as liveLens.ts. Rectify the held frame onto this grid."""
    try:
        cal = CalibrationCreate.model_validate(calibration.data)
        if cal.registration != "registered" or not cal.resolution:
            return None
        w, h = cal.resolution
        if min(w, h) <= 0:
            return None
        fx, fy, cx, cy = cal.intrinsics
        return s.DrawCamera(
            width=1280,
            height=720,
            pose=cal.pose,
            fx=fx * 1280 / w,
            fy=fy * 720 / h,
            cx=(cx + 0.5) * 1280 / w,
            cy=(cy + 0.5) * 720 / h,
        )
    except ValueError:
        return None


def target(
    db: Session, sensor: Sensor, captured: datetime, version: int | None = None
) -> s.DrawCamera:
    cal = db.scalar(
        select(Calibration)
        .where(Calibration.sensor_id == sensor.id, Calibration.created_at <= captured)
        .order_by(Calibration.version.desc())
        .limit(1)
    )
    camera = pinhole(cal) if cal else None
    if camera is None or (version is not None and (cal is None or cal.version != version)):
        raise ConflictError("No placed camera at capture", code="unplaced")
    return camera


def remaining(db: Session, settings: Settings, now: datetime) -> int:
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    charged = func.coalesce(DrawView.cost_micros, DrawView.reserved_micros)
    spent = db.scalar(select(func.sum(charged)).where(DrawView.created_at >= start))
    return max(0, settings.draw_daily_cap_cents * CENT - int(spent or 0))


def reserve(db: Session, settings: Settings, scene_id: UUID, value: s.DrawRequest) -> DrawView:
    # Match the scene roster, including retired sensors and soft-deleted visits.
    from app.api.v1.scenes import sensor

    # Serializes both retries and distinct places competing for the last daily slot.
    # Hold through commit. Settlement can only decrease the total.
    db.execute(text("SELECT pg_advisory_xact_lock(5810337223)"))
    now = utcnow()
    expire(db, now, scene_id)
    existing = db.scalar(
        select(DrawView).where(
            DrawView.scene_id == scene_id, DrawView.idempotency_key == value.idempotency_key
        )
    )
    request = value.model_dump(mode="json")
    if existing:
        if existing.request != request:
            raise ConflictError("Key already used for another request", code="key_reused")
        return existing
    if value.model not in settings.draw_models:
        raise ConflictError("Model unavailable", code="unavailable")
    amount = settings.draw_request_cap_cents * CENT
    if not amount or amount > remaining(db, settings, now):
        raise ConflictError("Draw limit reached", code="over_limit")
    # A retry can still read the original job even if the sensor has since retired.
    hidden = sensor(db, scene_id, value.hidden_sensor_id) if value.hidden_sensor_id else None
    camera = target(db, hidden, now) if hidden else value.camera
    row = DrawView(
        scene_id=scene_id,
        idempotency_key=value.idempotency_key,
        request=request,
        camera=camera.model_dump(),
        created_at=now,
        deadline=now + timedelta(seconds=settings.draw_timeout_seconds),
        reserved_micros=amount,
        skipped=[{"sensor_id": str(hidden.id), "reason": "hidden"}] if hidden else [],
    )
    db.add(row)
    return row


def expire(db: Session, now: datetime, scene_id: UUID | None = None) -> None:
    stmt = update(DrawView).where(DrawView.status.in_(ACTIVE), DrawView.deadline <= now)
    if scene_id is not None:
        stmt = stmt.where(DrawView.scene_id == scene_id)
    db.execute(
        stmt.values(
            status="failed",
            stage="failed",
            error_code="timeout",
            cost_micros=DrawView.reserved_micros,
            finished_at=DrawView.deadline,
        )
    )


def job(row: DrawView) -> s.DrawJob:
    url = f"/api/v1/scenes/{row.scene_id}/draw/jobs/{row.id}"
    done = row.status == "done"
    return s.DrawJob.model_validate(
        dict(
            id=row.id,
            status=row.status,
            stage=row.stage,
            model=row.request["model"],
            camera=row.camera,
            hidden_sensor_id=row.request["hidden_sensor_id"],
            instant=int(row.created_at.timestamp() * 1000),
            created_at=row.created_at,
            started_at=row.started_at,
            deadline=row.deadline,
            finished_at=row.finished_at,
            reserved_usd=row.reserved_micros / USD,
            cost_usd=row.cost_micros / USD if row.cost_micros is not None else None,
            seconds=row.seconds,
            model_version=row.model_version,
            error_code=row.error_code,
            skipped=row.skipped,
            score=row.score,
            picture_url=url + "/picture" if done else None,
            real_photo_url=url + "/real-photo"
            if done and row.real_photo_offset_ms is not None
            else None,
            real_photo_offset_ms=row.real_photo_offset_ms,
        )
    )


def check_cost(row: DrawView, usd: float) -> int:
    if usd > row.reserved_micros / USD:
        raise ConflictError("Above draw reservation", code="over_limit")
    return int((Decimal(str(usd)) * USD).to_integral_value(rounding=ROUND_CEILING))


def progress(
    db: Session, settings: Settings, row: DrawView, value: s.DrawProgress, hidden: Sensor | None
) -> None:
    if (row.stage, value.stage) not in (
        ("collecting", "preparing"),
        ("preparing", "drawing"),
        ("drawing", "saving"),
    ):
        raise ConflictError("Invalid draw transition")
    if value.stage == "preparing":
        offset = value.real_photo_offset_ms
        if (hidden is None) != (offset is None):
            raise InvalidInputError("Expected an offset exactly for a hidden camera")
        if hidden and offset is not None:
            instant = int(row.created_at.timestamp() * 1000)
            if not 0 <= instant + offset <= int(utcnow().timestamp() * 1000):
                raise InvalidInputError("Invalid capture time")
            # Include calibrations made in the frame's millisecond.
            captured = row.created_at.replace(
                microsecond=row.created_at.microsecond // 1000 * 1000 + 999
            )
            camera = target(
                db, hidden, captured + timedelta(milliseconds=offset), value.calibration_version
            )
            if hidden.kind == "phone" and value.tracked_pose is None:
                raise InvalidInputError("Missing tracked camera pose")
            if value.tracked_pose:
                camera.pose = value.tracked_pose
            row.camera = camera.model_dump()
            row.real_photo_offset_ms = offset
    elif value.stage == "drawing":
        assert value.estimate_usd is not None
        check_cost(row, value.estimate_usd)
        if row.request["model"] not in settings.draw_models:
            raise ConflictError("Model unavailable", code="unavailable")
        if (
            row.created_at.date() != utcnow().date()
            or row.reserved_micros > settings.draw_request_cap_cents * CENT
        ):
            raise ConflictError("Draw reservation expired", code="over_limit")
        skipped = list(row.skipped)
        for item in value.skipped:
            if item.reason == "hidden" or (hidden and item.sensor_id == hidden.id):
                if not hidden or item.sensor_id != hidden.id or item.reason != "hidden":
                    raise InvalidInputError("Wrong hidden sensor")
            else:
                skipped.append({"sensor_id": str(item.sensor_id), "reason": item.reason})
        row.skipped = skipped
        row.status = "drawing"
    row.stage = value.stage


def fail(row: DrawView, value: s.DrawFail) -> None:
    row.cost_micros = row.reserved_micros if value.billed else 0
    if value.cost_usd is not None:
        row.cost_micros = check_cost(row, value.cost_usd)
    row.error_code = value.error_code
    row.status = row.stage = "failed"
    row.finished_at = utcnow()


def image_data(encoded: str) -> bytes:
    try:
        data = base64.b64decode(encoded, validate=True)
        with Image.open(io.BytesIO(data), formats=["PNG", "JPEG"]) as image:
            if image.size != (1280, 720) or getattr(image, "n_frames", 1) != 1:
                raise ValueError
            image.load()
        return data
    except (ValueError, OSError, Image.DecompressionBombError) as exc:
        raise InvalidInputError("Expected a 1280x720 PNG or JPEG") from exc


def key(row: DrawView, kind: str) -> str:
    return f"{blob_store.place_prefix(row.scene_id)}draw/{row.id}/{kind}"


def media(data: bytes) -> str:
    return "image/png" if data.startswith(b"\x89PNG") else "image/jpeg"


def finish(row: DrawView, value: s.DrawFinish, storage: ObjectStorage) -> None:
    if row.status != "drawing":
        raise ConflictError("Draw has not been authorized")
    if (row.real_photo_offset_ms is None) != (value.real_photo is None):
        raise InvalidInputError("Expected a real photo exactly for a hidden camera")
    cost = check_cost(row, value.cost_usd)
    picture = image_data(value.picture)
    real = image_data(value.real_photo) if value.real_photo else None
    storage.put_object(
        key(row, "picture"), picture, media(picture), cache_control="private, no-store"
    )
    if real:
        storage.put_object(
            key(row, "real-photo"), real, media(real), cache_control="private, no-store"
        )
    row.seconds = value.seconds
    row.model_version = value.model_version
    row.cost_micros = cost
    row.status = row.stage = "done"
    row.finished_at = utcnow()
