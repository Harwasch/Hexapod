"""Resolve valid time only after excluding revisions unknown at the belief cutoff."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.orm import Session

from app.models.scene import Element, Revision, SceneEvent, SceneScan
from app.schemas import scene as s

MODEL_PREFIX = "agent:model:"


def agent_layer(layer: str) -> bool:
    return layer == "agent" or layer.startswith("agent/")


def publisher(element_id: str) -> str | None:
    """The sensor whose evidence an element belongs to, from its stable id.

    kf:<sensor>:<ms>, mesh:<sensor>:<anchor>, tile:kf:<sensor>:<ms> and the scan's
    textured mesh levels real:<sensor>:... (app/worker/mesh_publish.py). Shared
    elements (tile:place, agent, library) have no single publisher.
    """
    parts = element_id.split(":")
    if parts[0] == "tile" and len(parts) > 2 and parts[1] == "kf":
        return parts[2]
    if parts[0] in ("kf", "mesh", "real") and len(parts) > 2:
        return parts[1]
    return None


def hidden_publishers(
    db: Session, scene_id: UUID, *, include_unregistered: bool = False
) -> set[str]:
    """Deleted scans. Approximate scenes are shown (app/services/place_graph.py): only a
    legacy unregistered scan that 0054 did not mark approximate stays hidden."""
    hidden: ColumnElement[bool] = SceneScan.deleted_at.is_not(None)
    if not include_unregistered:
        hidden = hidden | (
            (SceneScan.result == "unregistered") & (SceneScan.placement != "approximate")
        )
    return {
        str(sid)
        for sid in db.scalars(
            select(SceneScan.sensor_id).where(
                SceneScan.scene_id == scene_id,
                SceneScan.sensor_id.is_not(None),
                hidden,
            )
        )
    }


def visible_elements(
    db: Session,
    scene_id: UUID,
    at: datetime,
    known: datetime,
    *,
    include_unregistered: bool = False,
    layer: str | None = None,
    class_name: str | None = None,
    ids: set[str] | None = None,
) -> list[s.ElementRead]:
    """Elements visible at `at` as believed at `known`; only those of `layer` and
    `class_name` when given, filtered in the database rather than after reading all."""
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
            Revision.element_id.is_not(None) if ids is None else Revision.element_id.in_(ids),
        )
        .subquery()
    )
    # Columns, not entities: a place shows thousands of elements, and putting each one
    # through the session's identity map cost more than reading it.
    stmt = (
        select(Element.id, Element.version, Element.created_at, Element.data, timeline.c.end_at)
        .join(timeline, Element.version == timeline.c.version)
        .where(
            Element.scene_id == scene_id,
            timeline.c.effective_at <= at,
            timeline.c.end_at.is_(None) | (timeline.c.end_at > at),
        )
        .order_by(Element.id)
    )
    if layer is not None:
        stmt = stmt.where(Element.data["layer"].as_string() == layer)
    if class_name is not None:
        stmt = stmt.where(Element.data["class_name"].as_string() == class_name)
    rows = db.execute(stmt)
    hidden = hidden_publishers(db, scene_id, include_unregistered=include_unregistered)
    return [
        s.ElementRead(**data, version=version, created_at=created_at, superseded_at=end)
        for element_id, version, created_at, data, end in rows.tuples()
        if publisher(element_id) not in hidden
        # Only harness publications own this prefix. Legacy shell and UUID rows
        # can share their keyframe evidence, so evidence cannot identify a model.
        and (not agent_layer(data["layer"]) or element_id.startswith(MODEL_PREFIX))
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
