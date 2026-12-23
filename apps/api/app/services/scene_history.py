"""Resolve valid time only after excluding revisions unknown at the belief cutoff."""

import re
from datetime import datetime
from uuid import UUID

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.scene import Element, Revision, SceneEvent, SceneScan
from app.schemas import scene as s

_UUID = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
# The retired rules-based worker's ids: agent:shell:<n> planes and agent:<uuid> objects.
_RULES_ID = re.compile(f"agent:(?:shell:[0-9]+|{_UUID})")
# Its evidence: <sensor>:<ms> frames (kf:-prefixed in the simulated demo), its library
# instance and change-worker moves. A model can cite the same frames.
_RULES_REF = re.compile(f"(?:kf:)?{_UUID}:[0-9]+|library/instances/[0-9]+/{_UUID}|change:.+")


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


def rules_agent(element: s.ElementRead) -> bool:
    """Written by the retired rules-based agent worker, not by an agent model.

    Identified by that worker's id and evidence scheme together, not by layer:
    the agent harness publishes on the same agent/* layers as agent:model:<key>
    with potentially just kf: evidence. Preserve that id or an agent/ or judge/
    reference when copying a model to a new scene.
    """
    return (
        element.layer.startswith("agent/")
        and _RULES_ID.fullmatch(element.id) is not None
        and bool(element.evidence_refs)
        and all(_RULES_REF.fullmatch(ref) for ref in element.evidence_refs)
    )


def hidden_publishers(
    db: Session, scene_id: UUID, *, include_unregistered: bool = False
) -> set[str]:
    """An unaligned scan has no place coordinates until an explicit move registers it."""
    hidden: ColumnElement[bool] = SceneScan.deleted_at.is_not(None)
    if not include_unregistered:
        hidden = hidden | (SceneScan.result == "unregistered")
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
    hidden = hidden_publishers(db, scene_id, include_unregistered=include_unregistered)
    rules = get_settings().scene_hide_rules_agent
    elements = (
        s.ElementRead(**e.data, version=e.version, created_at=e.created_at, superseded_at=end)
        for e, end in rows
        if publisher(e.id) not in hidden
    )
    return [e for e in elements if not (rules and rules_agent(e))]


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
