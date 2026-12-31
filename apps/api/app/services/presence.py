"""When each camera was on, for its line on the place's timeline.

No camera video is kept, and a camera that sees nothing change leaves no revision, so
nothing else tells a quiet camera from one that was off. The scene services ask for the
room roster every two seconds while they are up (`/scenes/active`): that one place notes
who was there. A camera seen again within `GAP` was on in between; the note is written at
most every `EVERY`, so a span may end that much early.

Phones are left out: their scans already say when they were on.
"""

import logging
from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import bindparam, select, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models.base import utcnow
from app.models.scene import Sensor, SensorPresence
from app.schemas import scene as s
from app.services.scene_history import deleted_sensors

log = logging.getLogger(__name__)

EVERY = timedelta(seconds=20)
GAP = timedelta(seconds=90)
MAX_SPANS = 5000

# One statement: carry on each camera's newest span if it is recent, else start a new one.
NOTE = text("""
    WITH seen AS (
        SELECT id FROM scene_sensors
        WHERE id = ANY(:ids) AND kind <> 'phone' AND NOT retired
    ), carried AS (
        UPDATE sensor_presence p SET ended_at = :now
        FROM (
            SELECT DISTINCT ON (sensor_id) sensor_id, started_at FROM sensor_presence
            WHERE sensor_id IN (SELECT id FROM seen) AND ended_at >= :recent
            ORDER BY sensor_id, started_at DESC
        ) last
        WHERE p.sensor_id = last.sensor_id AND p.started_at = last.started_at
        RETURNING p.sensor_id
    )
    INSERT INTO sensor_presence (sensor_id, started_at, ended_at)
    SELECT id, :now, :now FROM seen WHERE id NOT IN (SELECT sensor_id FROM carried)
    ON CONFLICT DO NOTHING
""").bindparams(bindparam("ids", type_=ARRAY(PGUUID(as_uuid=True))))


class Cameras:
    """Notes who is in the rooms, at most every `EVERY` for each sensor."""

    def __init__(self) -> None:
        self.noted: dict[UUID, datetime] = {}

    def saw(self, db: Session, present: Sequence[UUID], now: datetime | None = None) -> None:
        now = now or utcnow()
        # Only who is here now, so the map never outgrows the rooms.
        self.noted = {i: at for i, at in self.noted.items() if i in present}
        due = [i for i in present if i not in self.noted or now - self.noted[i] >= EVERY]
        if not due:
            return
        self.noted |= dict.fromkeys(due, now)
        try:
            db.execute(NOTE, {"ids": due, "now": now, "recent": now - GAP})
            db.commit()
        except SQLAlchemyError:
            # The live services wait for the roster; a timeline note is not worth failing it.
            db.rollback()
            log.warning("Camera presence not noted", exc_info=True)


CAMERAS = Cameras()


def sensors(
    db: Session, scene_id: UUID, start: datetime | None, end: datetime | None
) -> list[s.SensorActivity]:
    stmt = (
        select(SensorPresence)
        .join(Sensor, Sensor.id == SensorPresence.sensor_id)
        .where(Sensor.scene_id == scene_id, Sensor.id.not_in(deleted_sensors(db, scene_id)))
        .order_by(SensorPresence.started_at.desc())
        .limit(MAX_SPANS)
    )
    if start is not None:
        stmt = stmt.where(SensorPresence.ended_at >= start)
    if end is not None:
        stmt = stmt.where(SensorPresence.started_at <= end)
    spans: defaultdict[UUID, list[s.ActivitySpan]] = defaultdict(list)
    for row in reversed(list(db.scalars(stmt))):
        spans[row.sensor_id].append(s.ActivitySpan(start=row.started_at, end=row.ended_at))
    return [s.SensorActivity(id=i, spans=each) for i, each in spans.items()]
