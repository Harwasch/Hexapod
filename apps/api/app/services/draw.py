"""Draw reservations, calibrated targets and the live worker state machine."""

import base64
import io
from datetime import UTC, datetime, timedelta
from decimal import ROUND_CEILING, Decimal
from uuid import UUID

from PIL import Image
from sqlalchemy import case, func, or_, select, text, update
from sqlalchemy.orm import Session

from app.config import Settings
from app.models.base import utcnow
from app.models.draw import DrawView
from app.models.scene import Calibration, Element, SceneScan, Sensor
from app.schemas import draw as s
from app.schemas.scene import CalibrationCreate
from app.services import blob_store
from app.services import tenant_totals as totals
from app.services.errors import ConflictError, InvalidInputError, NotFoundError
from app.services.scene_history import hidden_publishers
from app.storage import ObjectStorage

CENT = 10_000
USD = 1_000_000
ACTIVE = ("queued", "collecting", "drawing")
QUEUE_LIMIT = timedelta(seconds=120)
PREP_LIMIT = timedelta(minutes=5)
# Shared by expiry and balance reads, including reservations in other scenes.
EXPIRES = func.least(
    DrawView.deadline,
    case(
        (DrawView.status == "queued", DrawView.created_at + QUEUE_LIMIT),
        (DrawView.status == "collecting", DrawView.created_at + PREP_LIMIT),
        else_=DrawView.deadline,
    ),
)
WARM_LEAD_MS = -1000  # The whole ±1 s window is already in the ring.
CAPTURE_LEAD_MS = 4000  # Watch republish plus the first key frame.
WORLDVERSE_MIN_CENTS = 69  # ceil(100 * (420 + 5 + 10) * USD_PER_SECOND) in draw/worldverse.py


def models(settings: Settings) -> list[s.DrawModel]:
    cap = settings.draw_request_cap_cents
    if not 0 < cap <= settings.draw_daily_cap_cents:
        return []
    return [m for m in settings.draw_models if m != "worldverse" or cap >= WORLDVERSE_MIN_CENTS]


def instant(row: DrawView) -> int | None:
    if row.started_at is None:
        return None
    return int(row.started_at.timestamp() * 1000) + int(
        (row.request or {}).get("lead_ms", CAPTURE_LEAD_MS)
    )


def placed(calibration: Calibration) -> bool:
    try:
        cal = CalibrationCreate.model_validate(calibration.data)
        return bool(
            cal.registration == "registered"
            and cal.resolution
            and min(cal.resolution) > 0
            and min(cal.intrinsics[:2]) > 0
        )
    except ValueError:
        return False


def placed_phones(db: Session, scene_id: UUID) -> set[UUID]:
    from app.api.v1.scenes import REGISTERED

    # Only measured registrations and tracked relocalizations. A hand or GPS
    # placement can be visible without putting tracking in the place frame.
    return set(
        db.scalars(
            select(Sensor.id)
            .join(SceneScan, SceneScan.sensor_id == Sensor.id)
            .where(
                Sensor.scene_id == scene_id,
                Sensor.kind == "phone",
                ~Sensor.retired,
                SceneScan.scene_id == scene_id,
                SceneScan.deleted_at.is_(None),
                SceneScan.result.in_((*REGISTERED, "relocalized")),
                SceneScan.placement.in_(("locked", "relocalized")),
            )
        )
    )


def check_camera(
    db: Session, sensor: Sensor, captured: datetime, version: int | None = None
) -> None:
    if sensor.kind == "phone":
        if version is not None or sensor.id not in placed_phones(db, sensor.scene_id):
            raise ConflictError("No placed phone at capture", code="unplaced")
        return
    cal = db.scalar(
        select(Calibration)
        .where(Calibration.sensor_id == sensor.id, Calibration.created_at <= captured)
        .order_by(Calibration.version.desc())
        .limit(1)
    )
    if not cal or not placed(cal) or (version is not None and cal.version != version):
        raise ConflictError("No placed camera at capture", code="unplaced")


def remaining(db: Session, settings: Settings, now: datetime, model: s.DrawModel) -> int:
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    # Status reads and reservations in other places may precede the expiry sweep.
    charged = case(
        (DrawView.status.in_(("queued", "collecting")) & (now >= EXPIRES), 0),
        else_=func.coalesce(DrawView.cost_micros, DrawView.reserved_micros),
    )
    spent = (
        totals.total(db, "draw", now=now, bucket=model)
        if totals.scoped(db)
        else db.scalar(
            select(func.sum(charged)).where(
                DrawView.created_at >= start, DrawView.request["model"].astext == model
            )
        )
    )
    return max(0, settings.draw_daily_cap_cents * CENT - int(spent or 0))


def picture_usd(db: Session, settings: Settings, now: datetime, model: s.DrawModel) -> float | None:
    if model == "atlas":
        return settings.draw_atlas_picture_cents / 100 or None
    average = (
        totals.number(db, "average", now=now, bucket=model)
        if totals.scoped(db)
        else db.scalar(
            select(func.avg(DrawView.cost_micros)).where(
                DrawView.created_at >= now.replace(hour=0, minute=0, second=0, microsecond=0),
                DrawView.request["model"].astext == model,
                DrawView.status == "done",
            )
        )
    )
    if average is None:
        return settings.draw_request_cap_cents / 100
    return float(average) / USD or None


def reserve(
    db: Session, settings: Settings, scene_id: UUID, value: s.DrawRequest, group: UUID | None = None
) -> DrawView:
    # Match the scene roster, including retired sensors and soft-deleted visits.
    from app.api.v1.scenes import sensor

    # Serializes both retries and distinct places competing for the last daily slot.
    # Hold through commit. Settlement can only decrease the total.
    # Check the supplied group during the same round trip. Without a group
    # (legacy clients), only an entirely approximate place is known to be
    # wrong. A place with no scans can still draw from fixed cameras alone.
    measured = SceneScan.placement != "approximate"
    # History exposes unregistered approximate visits when they have elements.
    # Match scene_history.publisher without counting a stopped, empty visit.
    visible = (
        select(Element.id)
        .where(
            Element.scene_id == scene_id,
            Element.superseded_at.is_(None),
            or_(
                *(
                    Element.id.like(func.concat(prefix, SceneScan.sensor_id, ":%"))
                    for prefix in ("kf:", "mesh:", "real:", "tile:kf:")
                )
            ),
        )
        .exists()
    )
    matches = select(func.bool_or(measured)).where(
        SceneScan.scene_id == scene_id,
        SceneScan.deleted_at.is_(None),
        SceneScan.sensor_id.is_not(None),
        SceneScan.result != "pending",
        (SceneScan.result != "unregistered")
        | (~measured & (SceneScan.stopped_at.is_(None) | visible)),
    )
    if group is not None:
        matches = matches.where(func.coalesce(SceneScan.scene_group, SceneScan.id) == group)
    lock = select(func.pg_advisory_xact_lock(5810337223), matches.scalar_subquery())
    aligned = db.execute(lock).one()[1]
    now = utcnow()
    # Wait for any pending authorization before releasing an expired slot,
    # including one held by another place.
    expire(db, now)
    existing = db.scalar(
        select(DrawView).where(
            DrawView.scene_id == scene_id, DrawView.idempotency_key == value.idempotency_key
        )
    )
    request = value.model_dump(mode="json")
    if existing:
        # Worker metadata shares the JSON column but isn't part of the owner's request.
        original = existing.request.copy()
        original.pop("atlas_cleanup", None)
        original.pop("draw_consent", None)
        original.pop("unconfirmed_assets", None)
        original.pop("diagnostics", None)
        original.pop("context", None)
        original.pop("lead_ms", None)
        original.setdefault("automatic", False)
        if original != request:
            raise ConflictError("Key already used for another request", code="key_reused")
        return existing
    if aligned is False or (aligned is None and group is not None):
        raise ConflictError("Not lined up", code="unplaced")
    if value.model not in models(settings):
        raise ConflictError("Model unavailable", code="unavailable")
    if value.automatic:
        # Under the reservation lock there is only one waiter. Release it before
        # checking the balance. A refused replacement rolls this update back.
        db.execute(
            update(DrawView)
            .where(
                DrawView.scene_id == scene_id,
                DrawView.status == "queued",
                DrawView.request["automatic"].astext == "true",
            )
            .values(status="failed", error_code="cancelled", cost_micros=0, finished_at=now)
        )
    amount = settings.draw_request_cap_cents * CENT
    if amount > remaining(db, settings, now, value.model):
        raise ConflictError("Draw limit reached", code="over_limit")
    # A retry can still read the original job even if the sensor has since retired.
    hidden = sensor(db, scene_id, value.hidden_sensor_id) if value.hidden_sensor_id else None
    if hidden:
        check_camera(db, hidden, now)
    row = DrawView(
        scene_id=scene_id,
        idempotency_key=value.idempotency_key,
        request=request,
        camera=value.camera.model_dump(),
        created_at=now,
        deadline=now + timedelta(seconds=settings.draw_timeout_seconds),
        reserved_micros=amount,
        skipped=[{"sensor_id": str(hidden.id), "reason": "hidden"}] if hidden else [],
    )
    db.add(row)
    return row


def overdue(row: DrawView, now: datetime) -> bool:
    """Same cutoffs as EXPIRES for a job already loaded by a reader."""
    return row.status in ACTIVE and (
        now >= row.deadline
        or (row.status == "queued" and now >= row.created_at + QUEUE_LIMIT)
        or (row.status == "collecting" and now >= row.created_at + PREP_LIMIT)
    )


def expire(db: Session, now: datetime, scene_id: UUID | None = None) -> None:
    stmt = update(DrawView).where(DrawView.status.in_(ACTIVE), now >= EXPIRES)
    if scene_id is not None:
        stmt = stmt.where(DrawView.scene_id == scene_id)
    db.execute(
        stmt.values(
            status="failed",
            error_code=case(
                (
                    (DrawView.status == "queued")
                    & (DrawView.created_at + QUEUE_LIMIT <= DrawView.deadline),
                    "unavailable",
                ),
                else_="timeout",
            ),
            cost_micros=case((DrawView.status == "drawing", DrawView.reserved_micros), else_=0),
            finished_at=EXPIRES,
        )
    )


def job(row: DrawView) -> s.DrawJob:
    url = f"/api/v1/scenes/{row.scene_id}/draw/jobs/{row.id}"
    done = row.status == "done"
    # Keep the last stage in the row. Older failures overwrote it with "failed".
    failed = row.status == "failed"
    diagnostics = row.request.get("diagnostics", {})
    return s.DrawJob.model_validate(
        dict(
            id=row.id,
            status=row.status,
            stage="failed" if failed else row.stage,
            failed_stage=row.stage if failed and row.stage != "failed" else None,
            context=row.request.get("context"),
            step=diagnostics.get("step"),
            step_seconds=diagnostics.get("step_seconds"),
            model=row.request["model"],
            automatic=row.request.get("automatic", False),
            camera=row.camera,
            hidden_sensor_id=row.request["hidden_sensor_id"],
            instant=instant(row),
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
            cleanup_pending="atlas_cleanup" in row.request
            and not row.request.get("unconfirmed_assets"),
            unconfirmed_assets=row.request.get("unconfirmed_assets", 0),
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
            stamp = instant(row)
            assert stamp is not None and value.real_photo_camera is not None
            if not 0 <= stamp + offset <= int(utcnow().timestamp() * 1000):
                raise InvalidInputError("Invalid capture time")
            captured = datetime.fromtimestamp((stamp + offset) / 1000, UTC) + timedelta(
                microseconds=999
            )
            if hidden.kind != "phone" and value.calibration_version is None:
                raise InvalidInputError("Expected a calibration version")
            check_camera(db, hidden, captured, value.calibration_version)
            # The worker has the exact decoded dimensions and tracked pose for this frame.
            row.camera = value.real_photo_camera.model_dump()
            row.real_photo_offset_ms = offset
    elif value.stage == "drawing":
        assert value.estimate_usd is not None
        check_cost(row, value.estimate_usd)
        if row.request["model"] not in models(settings):
            raise ConflictError("Model unavailable", code="unavailable")
        now = utcnow()
        if (
            row.deadline <= now
            or row.created_at + PREP_LIMIT <= now
            or row.created_at.date() != now.date()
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
        if not value.source_sensor_ids:
            raise InvalidInputError("Missing draw sources")
        sources = set(value.source_sensor_ids)
        if value.photos is not None:
            excluded = {item.sensor_id for item in value.skipped}
            if any(
                (hidden and p.sensor_id == hidden.id)
                or (p.source == "live" and p.sensor_id in excluded)
                for p in value.photos
            ):
                raise InvalidInputError("Excluded photo")
            live = sum(p.source == "live" for p in value.photos)
            context = s.DrawContext(
                slots=s.CONTEXT_SLOTS, photos=value.photos, live=live, scan=len(value.photos) - live
            )
            row.request = {**row.request, "context": context.model_dump(mode="json")}
        if value.diagnostics:
            row.request = {**row.request, "diagnostics": value.diagnostics.model_dump()}
        if hidden:
            sources.add(hidden.id)
        if settings.organizations:
            referenced = sources | {skipped_item.sensor_id for skipped_item in value.skipped}
            current = set(
                db.scalars(
                    select(Sensor.id).where(
                        Sensor.scene_id == row.scene_id,
                        Sensor.id.in_(referenced),
                        ~Sensor.retired,
                    )
                )
            )
            hidden_ids = hidden_publishers(db, row.scene_id, include_unregistered=True)
            if referenced != current or hidden_ids.intersection(map(str, referenced)):
                raise NotFoundError("draw", row.id)
        if value.atlas_frames is not None:
            if row.request["model"] != "atlas":
                raise InvalidInputError("Expected an Atlas draw")
            # A worker can die between submission and recording the ID.
            # Serialize admission across places, including restarted processes.
            db.execute(text("SELECT pg_advisory_xact_lock(5810337224)"))
            pending = DrawView.request["atlas_cleanup"]
            # A place that never restarts its worker must not hold every place forever.
            if db.scalar(
                select(DrawView.id)
                .where(
                    pending["running"].astext == "true",
                    DrawView.deadline > now - timedelta(minutes=10),
                )
                .limit(1)
            ):
                raise ConflictError("Picture already running", code="unavailable")
            row.request = {
                **row.request,
                "atlas_cleanup": {
                    "start": int(now.timestamp()),
                    "frames": value.atlas_frames,
                    "running": True,
                },
            }
        row.source_sensor_ids = sorted(sources)
        row.skipped = skipped
        row.status = "drawing"
    row.stage = value.stage


def fail(row: DrawView, value: s.DrawFail) -> None:
    row.cost_micros = row.reserved_micros if value.billed else 0
    if value.cost_usd is not None:
        cost = check_cost(row, value.cost_usd)
        # WorldVerse has no final meter on a lost or failed remote call.
        if not (
            row.request["model"] == "worldverse"
            and value.error_code in ("timeout", "provider_error")
        ):
            row.cost_micros = cost
    if value.diagnostics:
        row.request = {**row.request, "diagnostics": value.diagnostics.model_dump()}
    row.error_code = value.error_code
    row.status = "failed"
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
    if value.unconfirmed_assets and row.request["model"] != "atlas":
        raise InvalidInputError("Expected an Atlas draw")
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
    # A picture proves that even an initially pending operation finished.
    if record := row.request.get("atlas_cleanup"):
        row.request = {**row.request, "atlas_cleanup": dict(record, running=False)}
    # A cleanup report can beat a retried finish to the database.
    if value.unconfirmed_assets and "unconfirmed_assets" not in row.request:
        row.request = {**row.request, "unconfirmed_assets": value.unconfirmed_assets}
    if value.diagnostics:
        row.request = {**row.request, "diagnostics": value.diagnostics.model_dump()}
    row.seconds = value.seconds
    row.model_version = value.model_version
    row.cost_micros = cost
    row.status = row.stage = "done"
    row.finished_at = utcnow()
