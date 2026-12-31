"""A place's alerts in its owner's words, and the check its cameras ask for."""

import logging
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request

from app.api.deps import DbSession, SettingsDep
from app.api.gate import caller_of
from app.api.scene_access import viewer
from app.api.v1.scenes import append, operator, scene, sensor
from app.models.base import utcnow
from app.models.scene import SceneAlert
from app.schemas import scene as s
from app.services import alert_spend, alerts, consents
from app.services.errors import ConflictError, ForbiddenError, NotFoundError

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/scenes/{scene_id}/alerts", tags=["scenes"])


def checker(settings: SettingsDep) -> alerts.Checker | None:
    return alerts.Checker(settings) if settings.anthropic_api_key else None


def find(db: DbSession, scene_id: UUID, alert_id: UUID) -> SceneAlert:
    row = db.get(SceneAlert, alert_id)
    if row is None or row.scene_id != scene_id:
        raise NotFoundError("alert", alert_id)
    return row


@router.get("", dependencies=viewer)
def read_alerts(request: Request, scene_id: UUID, db: DbSession, settings: SettingsDep) -> s.Alerts:
    place = scene(db, scene_id)
    return s.Alerts(
        available=alerts.allowed(settings, place)
        and (
            not settings.rights
            or bool(
                consents.current(
                    db, caller_of(request).person_id, consents.PROVIDER, settings.provider_version
                )
            )
            or consents.permitted(db, settings, scene_id, purpose="alerts")
        ),
        paused_until=alerts.paused_until(db, settings, place),
        alerts=[s.AlertRead.model_validate(row) for row in alerts.of(db, scene_id)],
    )


@router.post("", dependencies=viewer, status_code=201)
def add_alert(
    request: Request, scene_id: UUID, value: s.AlertCreate, db: DbSession, settings: SettingsDep
) -> s.AlertRead:
    place = scene(db, scene_id, lock=True)
    if not alerts.allowed(settings, place):
        raise ForbiddenError("Alerts are off for this place")
    if settings.rights:
        consents.bind(db, settings, caller_of(request).person_id, scene_id, purpose="alerts")
    if len(alerts.of(db, scene_id)) >= alerts.MAX_ALERTS:
        raise ConflictError("Too many alerts")
    row = SceneAlert(scene_id=scene_id, **value.model_dump())
    db.add(row)
    db.commit()
    return s.AlertRead.model_validate(row)


@router.patch("/{alert_id}", dependencies=viewer)
def change_alert(
    request: Request,
    scene_id: UUID,
    alert_id: UUID,
    value: s.AlertUpdate,
    db: DbSession,
    settings: SettingsDep,
) -> s.AlertRead:
    scene(db, scene_id, lock=settings.rights)
    row = find(db, scene_id, alert_id)
    if settings.rights and value.text is not None:
        consents.bind(db, settings, caller_of(request).person_id, scene_id, purpose="alerts")
    for name, new in value.model_dump(exclude_none=True).items():
        setattr(row, name, new)
    db.commit()
    return s.AlertRead.model_validate(row)


@router.delete("/{alert_id}", dependencies=viewer, status_code=204)
def remove_alert(scene_id: UUID, alert_id: UUID, db: DbSession) -> None:
    """Its past marks stay in the history; the timeline shows only alerts that exist."""
    scene(db, scene_id)
    db.delete(find(db, scene_id, alert_id))
    db.commit()


@router.post("/check", dependencies=operator)
def check_alerts(
    scene_id: UUID,
    value: s.AlertCheck,
    db: DbSession,
    settings: SettingsDep,
    ask: Annotated[Any, Depends(checker)],
) -> list[s.AlertHit]:
    """The stills go to the model and nowhere else. Every hit is recorded here, not by the
    worker, so an alert removed while the model was thinking leaves no mark."""
    place = scene(db, scene_id)
    sensor(db, scene_id, value.sensor_id)
    if not consents.permitted(db, settings, scene_id, purpose="alerts"):
        return []
    if ask is None or not alerts.allowed(settings, place):
        raise ForbiddenError("Alerts are off for this place")
    rows = alerts.of(db, scene_id)
    if not rows:
        return []
    start = value.frames[0].at
    marked = alerts.last_marked(db, scene_id, start)
    wanted = [
        alerts.Wanted(
            row.id,
            row.text,
            (start - marked[str(row.id)]).total_seconds() if str(row.id) in marked else None,
        )
        for row in rows
    ]
    asked = utcnow()
    if alerts.count(db, scene_id, asked) > settings.alerts_daily_checks:
        db.rollback()
        raise HTTPException(429, "Daily checks used")
    if not alert_spend.reserve(db, settings, asked):
        db.rollback()
        raise HTTPException(429, "Daily spending limit reached")
    # Commit also hands the connection back: the model takes seconds.
    db.commit()
    try:
        answer = ask.check(wanted, value.frames)
    except alerts.CheckError as exc:
        logger.warning("Alert check failed (%s)", type(exc.__cause__ or exc).__name__)
        raise HTTPException(503, "Alert check unavailable") from None
    alert_spend.settle(db, asked.date(), answer.micros)
    # Before the place is locked: this row is everyone's.
    db.commit()
    if not answer.hits:
        return []
    head = scene(db, scene_id, lock=True)
    sensor(db, scene_id, value.sensor_id)
    left = {row.id: row.text for row in alerts.of(db, scene_id)}
    marked = alerts.last_marked(db, scene_id, start)
    out = []
    now = utcnow()
    for alert, at in answer.hits:
        before = marked.get(str(alert.id))
        # Reworded meanwhile: the answer was to another question.
        if left.get(alert.id) != alert.text or (before and abs(at - before) < alerts.SAME):
            continue
        event = s.EventCreate(
            kind=alerts.KIND,
            sensor_id=value.sensor_id,
            element_refs=[],
            payload={
                "alertId": str(alert.id),
                "label": alert.text,
                "source": "alerts",
                "provenance": "inferred",
                "evidenceRefs": [f"{value.sensor_id}:{round(at.timestamp() * 1000)}"],
            },
            time=at,
        )
        out.append((event, append(db, head, s.RevisionCreate(op="event", event=event), now)))
    db.flush()
    result = [
        s.AlertHit(event=event, revision=s.RevisionRead.model_validate(row)) for event, row in out
    ]
    db.commit()
    return result
