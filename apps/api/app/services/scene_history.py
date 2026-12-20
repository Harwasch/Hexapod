"""Resolve valid time only after excluding revisions unknown at the belief cutoff."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.scene import Element, Revision, SceneEvent
from app.schemas import scene as s


def visible_elements(
    db: Session, scene_id: UUID, at: datetime, known: datetime
) -> list[s.ElementRead]:
    # Include tombstones when building intervals. A late correction splits only
    # its own interval, without hiding subsequent observations of the same id.
    timeline = (
        select(
            Revision.version,
            Revision.effective_at,
            func.lead(Revision.effective_at)
            .over(
                partition_by=Revision.element_id, order_by=(Revision.effective_at, Revision.version)
            )
            .label("end_at"),
        )
        .where(
            Revision.scene_id == scene_id,
            Revision.created_at <= known,
            Revision.element_id.is_not(None),
        )
        .subquery()
    )
    rows = db.execute(
        select(Element, timeline.c.end_at)
        .join(timeline, Element.version == timeline.c.version)
        .where(
            Element.scene_id == scene_id,
            timeline.c.effective_at <= at,
            timeline.c.end_at.is_(None) | (timeline.c.end_at > at),
        )
        .order_by(Element.id)
    )
    return [
        s.ElementRead(**e.data, version=e.version, created_at=e.created_at, superseded_at=end)
        for e, end in rows
    ]


def visible_events(
    db: Session, scene_id: UUID, at: datetime | None, known: datetime
) -> list[s.SceneEventRead]:
    stmt = (
        select(SceneEvent)
        .join(
            Revision,
            (SceneEvent.scene_id == Revision.scene_id) & (SceneEvent.version == Revision.version),
        )
        .where(SceneEvent.scene_id == scene_id, Revision.created_at <= known)
    )
    if at:
        stmt = stmt.where(SceneEvent.time <= at)
    events = list(db.scalars(stmt.order_by(SceneEvent.time, SceneEvent.version)))
    replaced = {e.revises for e in events if e.revises}
    return [s.SceneEventRead.model_validate(e) for e in events if e.id not in replaced]
