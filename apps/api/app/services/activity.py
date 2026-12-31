"""Busy stretches of a place, for the timeline (contracts §4).

Computed from revision `effective_at` (the time a change is about). Consecutive
revisions closer than `GAP` merge into one span, so a scan's ten-a-second mesh batches are
one span and the idle minutes between visits are gaps the timeline can squeeze. One
grouped query (gaps and islands), never a scan of revisions in Python.
"""

from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.models.scene import Revision
from app.schemas import scene as s
from app.services import presence
from app.services.scene_history import visible_revision

GAP = timedelta(seconds=5)
MAX_SPANS = 5000


def activity(
    db: Session, scene_id: UUID, start: datetime | None, end: datetime | None
) -> s.Activity:
    window = [Revision.scene_id == scene_id, visible_revision(db, scene_id, require_live=True)]
    if start is not None:
        window.append(Revision.effective_at >= start)
    if end is not None:
        window.append(Revision.effective_at <= end)
    at = Revision.effective_at
    previous = func.lag(at).over(order_by=(at, Revision.version))
    marked = select(
        at.label("at"),
        Revision.version.label("version"),
        case((previous.is_(None), 1), (at - previous >= GAP, 1), else_=0).label("starts"),
    ).where(*window)
    marked_sq = marked.subquery()
    grouped = select(
        marked_sq.c.at,
        func.sum(marked_sq.c.starts)
        .over(order_by=(marked_sq.c.at, marked_sq.c.version))
        .label("island"),
    ).subquery()
    rows = db.execute(
        select(func.min(grouped.c.at), func.max(grouped.c.at))
        .group_by(grouped.c.island)
        .order_by(func.min(grouped.c.at))
        .limit(MAX_SPANS)
    ).all()
    last = db.scalar(select(func.max(Revision.effective_at)).where(*window))
    return s.Activity(
        spans=[s.ActivitySpan(start=low, end=high) for low, high in rows],
        last_change_at=last,
        sensors=presence.sensors(db, scene_id, start, end),
    )
