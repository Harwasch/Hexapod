"""Resolve valid time only after excluding revisions unknown at the belief cutoff."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.scene import Element, Revision, SceneEvent, SceneScan
from app.schemas import scene as s


def publisher(element_id: str) -> str | None:
    """The sensor whose evidence an element belongs to, from its stable id.

    kf:<sensor>:<ms>, mesh:<sensor>:<anchor> and tile:kf:<sensor>:<ms>. Shared
    elements (tile:place, agent, library) have no single publisher.
    """
    parts = element_id.split(":")
    if parts[0] == "tile" and len(parts) > 2 and parts[1] == "kf":
        return parts[2]
    if parts[0] in ("kf", "mesh") and len(parts) > 2:
        return parts[1]
    return None


def deleted_publishers(db: Session, scene_id: UUID) -> set[str]:
    """Sensors of soft-deleted visits. Their rows stay, hidden from every read."""
    return {
        str(sid)
        for sid in db.scalars(
            select(SceneScan.sensor_id).where(
                SceneScan.scene_id == scene_id,
                SceneScan.sensor_id.is_not(None),
                SceneScan.deleted_at.is_not(None),
            )
        )
    }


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
    hidden = deleted_publishers(db, scene_id)
    return [
        s.ElementRead(**e.data, version=e.version, created_at=e.created_at, superseded_at=end)
        for e, end in rows
        if publisher(e.id) not in hidden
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
