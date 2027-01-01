"""Resolve valid time only after excluding revisions unknown at the belief cutoff."""

from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import (
    ColumnElement,
    CompoundSelect,
    SQLColumnExpression,
    String,
    Subquery,
    Uuid,
    case,
    cast,
    func,
    or_,
    select,
    true,
    union,
)
from sqlalchemy.orm import Session

from app.models.scene import Element, Revision, Scene, SceneEvent, SceneScan
from app.schemas import scene as s
from app.services.errors import NotFoundError

MODEL_PREFIX = "agent:model:"
#: Events written in pairs when a scan changes places.
MOVES = ("arrived", "departed")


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


def pinned(db: Session) -> bool:
    scope = db.info.get("tenant_scope")
    return isinstance(scope, tuple) and scope[1] is not None


def deleted_sensors(db: Session, scene_id: UUID | None = None) -> CompoundSelect[tuple[UUID]]:
    """Sensors of soft-deleted visits: where each visit is, and where it was moved from,
    whose history still holds its old versions under its old sensor. Their evidence is
    hidden, not removed. In every place without `scene_id`."""
    here = select(SceneScan.sensor_id).where(
        SceneScan.sensor_id.is_not(None), SceneScan.deleted_at.is_not(None)
    )
    left = SceneEvent.payload["scan"]
    before = (
        select(cast(left["sensorId"].astext, Uuid))
        .join(SceneScan, SceneScan.id == cast(left["id"].astext, Uuid))
        .where(
            SceneEvent.kind == "departed",
            left["sensorId"].astext.is_not(None),
            SceneScan.deleted_at.is_not(None),
        )
    )
    if scene_id is not None:
        here = here.where(SceneScan.scene_id == scene_id)
        before = before.where(SceneEvent.scene_id == scene_id)
    if pinned(db):
        moved = func.public.teloverse_hidden().table_valued("scan_id", "sensor_id")
        return union(here, select(moved.c.sensor_id).where(moved.c.sensor_id.is_not(None)))
    return union(here, before)


def hidden_publishers(
    db: Session, scene_id: UUID, *, include_unregistered: bool = False, require_live: bool = False
) -> set[str]:
    """Deleted scans. Approximate scenes are shown (app/services/place_graph.py): only a
    legacy unregistered scan that 0054 did not mark approximate stays hidden."""
    # One statement: every preview a page loads asks this.
    hidden = deleted_sensors(db, scene_id)
    if not include_unregistered:
        hidden = union(
            hidden,
            select(SceneScan.sensor_id).where(
                SceneScan.scene_id == scene_id,
                SceneScan.sensor_id.is_not(None),
                SceneScan.result == "unregistered",
                SceneScan.placement != "approximate",
            ),
        )
    if require_live:
        # A live scene without hidden sensors yields one null. A missing or
        # deleted scene yields no rows. Check both in one database round trip.
        sensors = hidden.subquery()
        rows = db.scalars(
            select(sensors.c[0])
            .select_from(Scene)
            .outerjoin(sensors, true())
            .where(Scene.id == scene_id, Scene.deleted_at.is_(None))
        ).all()
        if not rows:
            raise NotFoundError("scene", scene_id)
        return {str(sid) for sid in rows if sid is not None}
    return {str(sid) for sid in db.scalars(hidden)}


def hidden_reference(ref: str, hidden: set[str]) -> bool:
    """Frames use either a stable element id or <sensor>:<frame>."""
    return (publisher(ref) or ref.partition(":")[0]) in hidden


def visible_revision(
    db: Session, scene_id: UUID, *, require_live: bool = False
) -> ColumnElement[bool]:
    """Apply current visibility before time filters and timeline aggregation.

    Match publisher() in SQL. Move events can name the scan without a sensor.
    Leave version numbers intact so that surviving previews remain addressable.
    """
    hidden = hidden_publishers(db, scene_id, require_live=require_live)
    return reference_sensor(Revision.element_id).not_in(hidden) & Revision.version.not_in(
        select(SceneEvent.version).where(SceneEvent.scene_id == scene_id, hidden_event(hidden))
    )


def reference_sensor(key: SQLColumnExpression[str | None]) -> ColumnElement[str]:
    return case(
        (func.starts_with(key, "tile:kf:"), func.split_part(key, ":", 3)),
        (func.split_part(key, ":", 1).in_(("kf", "mesh", "real")), func.split_part(key, ":", 2)),
        else_=func.coalesce(func.split_part(key, ":", 1), ""),
    )


def hidden_event(hidden: set[str]) -> ColumnElement[bool]:
    deleted = select(cast(SceneScan.id, String)).where(SceneScan.deleted_at.is_not(None))
    scan = SceneEvent.payload["scan"]
    ref = func.jsonb_array_elements_text(SceneEvent.element_refs).column_valued("ref")
    return or_(
        select(ref).where(reference_sensor(ref).in_(hidden)).exists(),
        cast(SceneEvent.sensor_id, String).in_(hidden),
        scan["sensorId"].astext.in_(hidden),
        scan["id"].astext.in_(deleted),
        SceneEvent.payload["scanId"].astext.in_(deleted),
    )


def deleted_scans(db: Session, events: Iterable[SceneEvent]) -> set[UUID]:
    """Of the scans these events say came or went, the soft-deleted ones."""
    named = {
        UUID(e.payload["scan"]["id"]) for e in events if e.kind in MOVES and "scan" in e.payload
    }
    if not named:
        return set()
    gone = select(SceneScan.id).where(SceneScan.id.in_(named), SceneScan.deleted_at.is_not(None))
    if pinned(db):
        moved = func.public.teloverse_hidden().table_valued("scan_id", "sensor_id")
        return set(
            db.scalars(union(gone, select(moved.c.scan_id).where(moved.c.scan_id.in_(named))))
        )
    return set(db.scalars(gone))


def without_scan(payload: dict[str, Any]) -> dict[str, Any]:
    """That something came or went, not which scan it was."""
    return {k: v for k, v in payload.items() if k not in ("scan", "copied")}


def _intervals(scene_id: UUID, known: datetime) -> Subquery:
    """Each element revision known at `known` with the instant its successor replaced it."""
    # Include tombstones when building intervals. A late correction splits only
    # its own interval, without hiding subsequent observations of the same id.
    return (
        select(
            Revision.element_id,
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


def _elements(
    db: Session,
    scene_id: UUID,
    timeline: Subquery,
    *where: ColumnElement[bool],
    include_unregistered: bool = False,
) -> list[s.ElementRead]:
    # Columns, not entities: a place shows thousands of elements, and putting each one
    # through the session's identity map cost more than reading it.
    rows = db.execute(
        select(Element.id, Element.version, Element.created_at, Element.data, timeline.c.end_at)
        # On the id too: the table's key is (scene, id, version), so a version alone cannot
        # use it, and Postgres compared every element with every revision's version.
        .join(
            timeline,
            (Element.id == timeline.c.element_id) & (Element.version == timeline.c.version),
        )
        .where(Element.scene_id == scene_id, *where)
        .order_by(Element.id, Element.created_at, Element.version)
    )
    hidden = hidden_publishers(db, scene_id, include_unregistered=include_unregistered)
    elements = [
        s.ElementRead(**data, version=version, created_at=created_at, superseded_at=end)
        for element_id, version, created_at, data, end in rows.tuples()
        if publisher(element_id) not in hidden
        # Only harness publications own this prefix. Legacy shell and UUID rows
        # can share their keyframe evidence, so evidence cannot identify a model.
        and (not agent_layer(data["layer"]) or element_id.startswith(MODEL_PREFIX))
    ]

    if hidden:
        for item in elements:
            item.evidence_refs = [
                ref for ref in item.evidence_refs if not hidden_reference(ref, hidden)
            ]
    return elements


def visible_elements(
    db: Session,
    scene_id: UUID,
    at: datetime,
    known: datetime,
    *,
    include_unregistered: bool = False,
    layer: str | None = None,
    class_name: str | None = None,
) -> list[s.ElementRead]:
    """Elements visible at `at` as believed at `known`; only those of `layer` and
    `class_name` when given, filtered in the database rather than after reading all."""
    timeline = _intervals(scene_id, known)
    where = [
        timeline.c.effective_at <= at,
        timeline.c.end_at.is_(None) | (timeline.c.end_at > at),
    ]
    if layer is not None:
        where.append(Element.data["layer"].as_string() == layer)
    if class_name is not None:
        where.append(Element.data["class_name"].as_string() == class_name)
    return _elements(db, scene_id, timeline, *where, include_unregistered=include_unregistered)


#: Element revisions read on each side of the asked instant, beside those already visible.
HISTORY_REVISIONS = 3000


def element_history(
    db: Session, scene_id: UUID, at: datetime, known: datetime, *, limit: int = HISTORY_REVISIONS
) -> tuple[datetime | None, datetime, list[s.ElementRead]]:
    """Every element revision visible at any instant of a stretch of time around `at`.

    A viewer moves through that stretch from this one answer. The stretch reaches `limit`
    revisions to each side: `(start, end, rows)`, with no start when it reaches the place's
    first revision, and `known` as its end when it reaches the newest.
    """
    at = min(at, known)
    changes = select(Revision.effective_at).where(
        Revision.scene_id == scene_id,
        Revision.created_at <= known,
        Revision.element_id.is_not(None),
    )
    start = db.scalar(
        changes.where(Revision.effective_at <= at)
        .order_by(Revision.effective_at.desc())
        .offset(limit)
        .limit(1)
    )
    beyond = db.scalar(
        changes.where(Revision.effective_at > at)
        .order_by(Revision.effective_at)
        .offset(limit)
        .limit(1)
    )
    # The first change left out is not part of the stretch.
    end = known if beyond is None else max(at, min(known, beyond - timedelta(microseconds=1)))
    timeline = _intervals(scene_id, known)
    where = [timeline.c.effective_at <= end]
    if start is not None:
        where.append(timeline.c.end_at.is_(None) | (timeline.c.end_at > start))
    return start, end, _elements(db, scene_id, timeline, *where)


def visible_events(
    db: Session, scene_id: UUID, at: datetime | None, known: datetime, *, require_live: bool = False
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
    hidden = hidden_publishers(db, scene_id, require_live=require_live)
    # Keep the redacted move markers used for replay. An ordinary observation
    # of a hidden scan, including its timestamp, leaves the timeline.
    stmt = stmt.where(SceneEvent.kind.in_(MOVES) | ~func.coalesce(hidden_event(hidden), False))
    events = list(db.scalars(stmt.order_by(SceneEvent.time, SceneEvent.version)))
    replaced = {e.revises for e in events if e.revises}
    gone = deleted_scans(db, events)
    shown = [(e, s.SceneEventRead.model_validate(e)) for e in events if e.id not in replaced]
    for event, row in shown:
        row.element_refs = [ref for ref in row.element_refs if not hidden_reference(ref, hidden)]
        if str(row.sensor_id) in hidden:
            row.sensor_id = None
        if (
            event.kind in MOVES
            and "scan" in row.payload
            and UUID(row.payload["scan"]["id"]) in gone
        ):
            row.payload = without_scan(row.payload)
    return [row for _, row in shown]
