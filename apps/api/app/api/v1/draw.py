"""Founder draw requests and the room worker's single-use lease."""

from collections.abc import Iterable
from datetime import timedelta
from typing import Annotated, Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import aliased

from app.api.deps import DbSession, RequireWriteToken, SettingsDep, Storage
from app.api.gate import caller_of
from app.api.v1.scenes import SnapshotReader, draw_enabled, draw_owner, scene, sensor, snapshot
from app.config import get_settings
from app.models import Capture
from app.models.account import FOUNDER_ACCOUNT_ID, Account
from app.models.base import utcnow
from app.models.draw import DrawView
from app.models.scene import Calibration, Scene, SceneScan, Sensor
from app.schemas import draw as s
from app.services import alert_spend, audit, consents, draw, live_wake
from app.services.errors import ConflictError, ForbiddenError, NotFoundError
from app.services.photo_poses import draw_snapshot
from app.services.scene_history import deleted_sensors


def enabled(
    scene_id: UUID, settings: SettingsDep, db: DbSession, response: Response, request: Request
) -> None:
    response.headers["Cache-Control"] = "private, no-store"
    if (
        settings.rights
        and caller_of(request).service == "live"
        and request.scope.get("endpoint") in (open_deletions, draw_progress)
        and db.scalar(select(Scene.owner_id).where(Scene.id == scene_id)) == FOUNDER_ACCOUNT_ID
    ):
        # The original lease may finish provider cleanup even after the room closes.
        # Non-settlement progress below still requires the active room.
        return
    if not draw_enabled(settings, scene(db, scene_id)):
        raise NotFoundError("draw", scene_id)


def founder(request: Request) -> None:
    if not draw_owner(caller_of(request)):
        raise ForbiddenError("Founder only")


def live(request: Request) -> None:
    if caller_of(request).service != "live":
        raise ForbiddenError("Room worker required")


router = APIRouter(
    prefix="/scenes/{scene_id}/draw",
    tags=["draw"],
    dependencies=[Depends(enabled), RequireWriteToken],
)
owner = [Depends(founder)]
worker = [Depends(live)]
one = "/jobs/{draw_id}"


def room_source(db: DbSession, scene_id: UUID) -> None:
    # Check inside the reader's transaction as well as at route entry.
    if not audit.enabled(db):
        return
    # The snapshot already filters deleted publishers. Check all of its captures
    # against the same owner in one query, independent of the number of scans.
    foreign = (
        select(SceneScan.id)
        .join(Capture, Capture.id == SceneScan.capture_id)
        .where(
            SceneScan.scene_id == Scene.id,
            SceneScan.deleted_at.is_(None),
            Capture.owner_id != Scene.owner_id,
        )
        .exists()
    )
    if not db.scalar(
        select(Scene.id)
        .join(Account, Account.id == Scene.owner_id)
        .where(
            Scene.id == scene_id,
            Scene.owner_id == FOUNDER_ACCOUNT_ID,
            Scene.deleted_at.is_(None),
            Account.deleted_at.is_(None),
            Account.suspended_at.is_(None),
            ~foreign,
        )
    ):
        raise NotFoundError("draw", scene_id)


@router.get("/snapshot", dependencies=worker)
def scan_snapshot(scene_id: UUID, db: SnapshotReader) -> dict[str, Any]:
    room_source(db, scene_id)
    return draw_snapshot(db, snapshot(scene_id, db))


def find(db: DbSession, scene_id: UUID, draw_id: UUID, *, lock: bool = False) -> DrawView:
    stmt = select(DrawView).where(DrawView.id == draw_id, DrawView.scene_id == scene_id)
    row = db.scalar(stmt.with_for_update() if lock else stmt)
    if not row:
        raise NotFoundError("draw", draw_id)
    return row


def shown(db: DbSession, scene_id: UUID, rows: Iterable[DrawView]) -> list[DrawView]:
    """Those drawn from no deleted scan. The purge deletes the others with their scan."""
    gone = set(db.scalars(deleted_sensors(db, scene_id)))
    if gone and audit.enabled(db):
        hidden = {str(sensor_id) for sensor_id in gone}
        rows = (
            row
            for row in rows
            if row.request.get("hidden_sensor_id") not in hidden
            and not any(entry["sensor_id"] in hidden for entry in row.skipped)
        )
    return [row for row in rows if not gone.intersection(row.source_sensor_ids)]


def require_shown(db: DbSession, row: DrawView) -> DrawView:
    if (row.source_sensor_ids or audit.enabled(db)) and not shown(db, row.scene_id, [row]):
        raise NotFoundError("draw", row.id)
    return row


def find_shown(db: DbSession, scene_id: UUID, draw_id: UUID, *, lock: bool = False) -> DrawView:
    return require_shown(db, find(db, scene_id, draw_id, lock=lock))


def leased(
    db: DbSession,
    scene_id: UUID,
    draw_id: UUID,
    lease: UUID,
    *,
    settling: bool = False,
    refused: bool = False,
) -> DrawView:
    row = find(db, scene_id, draw_id, lock=True)
    if settling and row.lease == lease:
        if row.status == "done":
            return row
        # A definitive 429 can cross expiry. Only the original worker may
        # release a timed-out reservation with no known operation.
        record = row.request.get("atlas_cleanup")
        if (
            refused
            and record
            and not record.get("operation_id")
            and (
                row.status == "drawing" or (row.status == "failed" and row.error_code == "timeout")
            )
        ):
            return row
    if (
        row.status not in ("collecting", "drawing")
        or row.lease != lease
        or row.deadline <= utcnow()
        or (row.status == "collecting" and row.created_at + draw.PREP_LIMIT <= utcnow())
    ):
        raise ConflictError("Inactive draw lease", code="lease_lost")
    return row


@router.get("/status", dependencies=owner)
def draw_status(
    request: Request, scene_id: UUID, settings: SettingsDep, db: DbSession
) -> s.DrawStatus:
    now = utcnow()
    phones = draw.placed_phones(db, scene_id)
    sensors = db.execute(
        select(Sensor, Calibration)
        .outerjoin(
            Calibration,
            (Calibration.sensor_id == Sensor.id)
            & (Calibration.version == Sensor.calibration_version),
        )
        .where(
            Sensor.scene_id == scene_id,
            ~Sensor.retired,
            Sensor.id.not_in(deleted_sensors(db, scene_id)),
        )
        .order_by(Sensor.name, Sensor.id)
    )
    models = draw.models(settings)
    if (
        settings.rights
        and "atlas" in models
        and not consents.current(
            db, caller_of(request).person_id, consents.DRAW_PROVIDER, settings.draw_provider_version
        )
    ):
        models.remove("atlas")
    balances = {m: draw.remaining(db, settings, now, m) / draw.USD for m in models}
    return s.DrawStatus(
        enabled=True,
        models=models,
        request_limit_usd=settings.draw_request_cap_cents / 100,
        daily_limit_usd=settings.draw_daily_cap_cents / 100,
        remaining_usd=balances[models[0]] if models else 0,
        remaining_by_model_usd=balances,
        picture_usd={m: draw.picture_usd(db, settings, now, m) for m in models},
        resets_at=alert_spend.renews(now),
        sensors=[
            s.DrawSensor.model_validate(row)
            for row, cal in sensors
            if (row.id in phones if row.kind == "phone" else cal and draw.placed(cal))
        ],
    )


@router.post("", dependencies=owner, status_code=202)
def request_draw(
    request: Request,
    scene_id: UUID,
    value: s.DrawRequest,
    settings: SettingsDep,
    db: DbSession,
    scene_group: Annotated[UUID | None, Query(alias="sceneGroup")] = None,
) -> s.DrawJob:
    decision = None
    if settings.rights and value.model == "atlas":
        decision = consents.current(
            db, caller_of(request).person_id, consents.DRAW_PROVIDER, settings.draw_provider_version
        )
        if not decision:
            raise ForbiddenError("World Labs consent required.")
    row = draw.reserve(db, settings, scene_id, value, scene_group)
    created = row in db.new
    if created and decision:
        row.request = {**row.request, "draw_consent": str(decision.id)}
    if created and settings.organizations:
        db.flush()
        audit.record(db, FOUNDER_ACCOUNT_ID, "draw.requested", row.id)
    # Resolve the key first, even when the original picture is now hidden.
    require_shown(db, row)
    db.commit()
    if row.status == "queued":
        live_wake.WAKER.nudge(settings)
    return draw.job(row)


@router.post(one + "/cancel", dependencies=owner)
def cancel_draw(scene_id: UUID, draw_id: UUID, db: DbSession) -> s.DrawJob:
    draw.expire(db, utcnow(), scene_id)
    row = find_shown(db, scene_id, draw_id, lock=True)
    # An automatic cancellation can race authorization. Let an authorized
    # worker settle normally even when the viewer has already moved on.
    if row.status == "drawing" and row.request.get("automatic"):
        db.commit()
        return draw.job(row)
    if row.status in draw.ACTIVE:
        row.cost_micros = row.reserved_micros if row.status == "drawing" else 0
        row.status = "failed"
        row.error_code = "cancelled"
        audit.record(db, FOUNDER_ACCOUNT_ID, "draw.cancelled", row.id)
        row.finished_at = utcnow()
    db.commit()
    return draw.job(row)


@router.get("/jobs", dependencies=owner)
def list_draws(scene_id: UUID, db: DbSession) -> list[s.DrawJob]:
    draw.expire(db, utcnow(), scene_id)
    db.commit()
    rows = db.scalars(
        select(DrawView).where(DrawView.scene_id == scene_id).order_by(DrawView.created_at.desc())
    )
    return [draw.job(row) for row in shown(db, scene_id, rows)]


@router.get(one, dependencies=owner)
def get_draw(scene_id: UUID, draw_id: UUID, db: DbSession) -> s.DrawJob:
    row = find_shown(db, scene_id, draw_id)
    now = utcnow()
    if draw.overdue(row, now):
        # Recheck in SQL in case a concurrent claim or finish won the race.
        draw.expire(db, now, scene_id)
        db.commit()
        db.refresh(row)
    return draw.job(row)


@router.put(one + "/score", dependencies=owner)
def score_draw(scene_id: UUID, draw_id: UUID, value: s.DrawScore, db: DbSession) -> s.DrawJob:
    row = find_shown(db, scene_id, draw_id, lock=True)
    if row.status != "done":
        raise ConflictError("No picture to score")
    row.score = value.score
    audit.record(db, FOUNDER_ACCOUNT_ID, "draw.scored", row.id)
    db.commit()
    return draw.job(row)


def pixels(row: DrawView, storage: Storage, kind: str) -> Response:
    if row.status != "done" or (kind == "real-photo" and row.real_photo_offset_ms is None):
        raise NotFoundError(kind, row.id)
    data = storage.get_object(draw.key(row, kind))
    return Response(
        content=data,
        media_type=draw.media(data),
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


images: dict[int | str, dict[str, Any]] = {
    200: {
        "content": {
            mime: {"schema": {"type": "string", "format": "binary"}}
            for mime in ("image/png", "image/jpeg")
        }
    }
}


@router.get(one + "/picture", dependencies=owner, response_class=Response, responses=images)
def draw_picture(scene_id: UUID, draw_id: UUID, db: DbSession, storage: Storage) -> Response:
    return pixels(find_shown(db, scene_id, draw_id), storage, "picture")


@router.get(one + "/real-photo", dependencies=owner, response_class=Response, responses=images)
def draw_real_photo(scene_id: UUID, draw_id: UUID, db: DbSession, storage: Storage) -> Response:
    return pixels(find_shown(db, scene_id, draw_id), storage, "real-photo")


@router.get("/phones", dependencies=worker, include_in_schema=False)
def draw_phones(scene_id: UUID, db: DbSession) -> list[UUID]:
    return sorted(draw.placed_phones(db, scene_id))


@router.post("/claim", dependencies=worker)
def claim_draw(
    scene_id: UUID, db: DbSession, value: s.DrawClaimRequest | None = None
) -> s.DrawClaim | None:
    settings = db.info["rights_settings"] if "rights_settings" in db.info else get_settings()
    now = utcnow()
    draw.expire(db, now, scene_id)
    room_source(db, scene_id)
    # The one queued row is locked by the winning claim. While it is in
    # flight, another worker can only reclaim that same expired lease.
    other = aliased(DrawView)
    busy = (
        select(other.id)
        .where(
            other.scene_id == scene_id,
            other.status.in_(("collecting", "drawing")),
            other.request["automatic"].astext == "true",
        )
        .exists()
    )
    row = db.scalar(
        select(DrawView)
        .where(
            DrawView.scene_id == scene_id,
            or_(
                and_(
                    DrawView.status == "queued",
                    or_(DrawView.request["automatic"].astext.is_distinct_from("true"), ~busy),
                ),
                and_(
                    DrawView.status == "collecting",
                    DrawView.heartbeat < now - timedelta(seconds=30),
                ),
            ),
        )
        .order_by(DrawView.created_at)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if (
        row is None
        or (audit.enabled(db) and not shown(db, scene_id, [row]))
        or not consents.draw_allowed(db, settings, scene_id, row.request)
    ):
        db.commit()
        return None
    if "diagnostics" in row.request:
        row.request = {k: v for k, v in row.request.items() if k != "diagnostics"}
    lead = draw.WARM_LEAD_MS if value and value.warm else draw.CAPTURE_LEAD_MS
    row.request = {**row.request, "lead_ms": lead}
    row.lease = uuid4()
    row.status = row.stage = "collecting"
    row.started_at = row.heartbeat = now
    row.real_photo_offset_ms = None
    audit.record(db, FOUNDER_ACCOUNT_ID, "draw.claimed", row.id)
    db.commit()
    return s.DrawClaim(lease=row.lease, job=draw.job(row))


@router.post(one + "/heartbeat", dependencies=worker)
def draw_heartbeat(scene_id: UUID, draw_id: UUID, value: s.DrawLease, db: DbSession) -> None:
    row = leased(db, scene_id, draw_id, value.lease)
    if value.step is not None:
        row.request = {**row.request, "diagnostics": value.model_dump(exclude={"lease"})}
    row.heartbeat = utcnow()
    db.commit()


@router.get("/cleanup", dependencies=worker)
def open_deletions(scene_id: UUID, db: DbSession, settings: SettingsDep) -> list[s.DrawRecovery]:
    if not settings.rights:
        room_source(db, scene_id)
    rows = db.scalars(
        select(DrawView).where(
            DrawView.scene_id == scene_id,
            DrawView.request["atlas_cleanup"].is_not(None),
        )
    )
    result = []
    visible: Iterable[DrawView] = rows
    if not settings.rights:
        visible = shown(db, scene_id, rows) if audit.enabled(db) else rows
    for row in visible:
        record = row.request["atlas_cleanup"]
        assert row.lease is not None
        result.append(
            s.DrawRecovery(
                job_id=row.id,
                lease=row.lease,
                camera=s.DrawCamera.model_validate(row.camera),
                operation_id=record.get("operation_id"),
                frames=record["frames"],
                start=record["start"],
                end=min(row.finished_at or row.deadline, row.deadline).timestamp(),
            )
        )
    return result


@router.post(one + "/progress", dependencies=worker)
def draw_progress(
    scene_id: UUID,
    draw_id: UUID,
    value: s.DrawProgress | s.DrawCleanup | s.DrawOperation,
    db: DbSession,
    settings: SettingsDep,
    storage: Storage,
) -> s.DrawJob:
    if isinstance(value, (s.DrawCleanup, s.DrawOperation)):
        # Only the original Atlas lease may report deletion after cancellation or settlement.
        row = find(db, scene_id, draw_id, lock=True)
        if (
            row.lease != value.lease
            or row.request["model"] != "atlas"
            or row.status not in ("drawing", "done", "failed")
        ):
            raise ConflictError("Inactive draw lease", code="lease_lost")
        data = row.request.copy()
        record = data.get("atlas_cleanup")
        if isinstance(value, s.DrawOperation):
            if not record or record.get("operation_id", value.operation_id) != value.operation_id:
                raise ConflictError("Unexpected operation")
            data["atlas_cleanup"] = dict(
                record,
                operation_id=value.operation_id,
                running=record["running"] and not value.terminal,
            )
        else:
            data["unconfirmed_assets"] = value.unconfirmed_assets
            if not value.unconfirmed_assets:
                data.pop("atlas_cleanup", None)
            elif record and value.terminal:
                data["atlas_cleanup"] = dict(record, running=False)
        row.request = data
        audit.record(
            db,
            FOUNDER_ACCOUNT_ID,
            "draw.operation" if isinstance(value, s.DrawOperation) else "draw.cleanup",
            row.id,
        )
        db.commit()
        return draw.job(row)
    if settings.rights:
        if settings.draw_view != "owner":
            raise NotFoundError("draw", scene_id)
        scene(db, scene_id)
    row = leased(db, scene_id, draw_id, value.lease)
    if value.stage == "drawing" and not storage.available:
        raise ConflictError("Picture storage unavailable", code="unavailable")
    sensor_id = row.request["hidden_sensor_id"]
    hidden = sensor(db, scene_id, UUID(sensor_id)) if sensor_id else None
    if value.stage == "drawing":
        if not consents.draw_allowed(db, settings, scene_id, row.request):
            raise ForbiddenError("Draw unavailable.")
        room_source(db, scene_id)
    draw.progress(db, settings, row, value, hidden)
    if value.stage == "drawing":
        audit.record(db, FOUNDER_ACCOUNT_ID, "draw.authorized", row.id)
    db.commit()
    return draw.job(row)


@router.post(one + "/finish", dependencies=worker)
def finish_draw(
    scene_id: UUID, draw_id: UUID, value: s.DrawFinish, db: DbSession, storage: Storage
) -> s.DrawJob:
    scene(db, scene_id, lock=True)
    row = leased(db, scene_id, draw_id, value.lease, settling=True)
    room_source(db, scene_id)
    if audit.enabled(db) and not shown(db, scene_id, [row]):
        raise NotFoundError("draw", row.id)
    if row.status != "done":
        draw.finish(row, value, storage)
        audit.record(db, FOUNDER_ACCOUNT_ID, "draw.finished", row.id)
    db.commit()
    return draw.job(row)


@router.post(one + "/fail", dependencies=worker)
def fail_draw(scene_id: UUID, draw_id: UUID, value: s.DrawFail, db: DbSession) -> s.DrawJob:
    row = leased(db, scene_id, draw_id, value.lease, settling=True, refused=not value.billed)
    if row.status != "done":
        draw.fail(row, value)
        audit.record(db, FOUNDER_ACCOUNT_ID, "draw.failed", row.id)
    db.commit()
    return draw.job(row)
