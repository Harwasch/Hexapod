"""Combine a read-only database and archive check with aggregated service counters."""

import fcntl
import json
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db import get_session_factory
from app.scripts.archive import archive_client
from app.scripts.ops_watch import Counters, Sample
from app.services.place_retention import RETENTION


def backup(reader: Any, bucket: str) -> datetime | None:
    newest: datetime | None = None
    for page in reader.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix="archive/"):
        for obj in page.get("Contents", []):
            if obj["Key"].endswith("/complete") and (not newest or newest < obj["LastModified"]):
                newest = obj["LastModified"]
    return newest


def erase(db: Session, now: datetime) -> int:
    return int(
        db.execute(
            text("""
        SELECT (SELECT count(*) FROM accounts WHERE deleted_at < :cutoff)
          + (SELECT count(*) FROM people WHERE deleted_at < :cutoff)
          + (SELECT count(*) FROM scenes WHERE deleted_at < :cutoff)
          + (SELECT count(*) FROM scene_scans WHERE deleted_at < :cutoff)
        """),
            dict(cutoff=now - RETENTION),
        ).scalar_one()
    )


def daily(counters: Path, now: datetime) -> int:
    """Reuse a successful observation for a day. Back off after failed attempts."""
    cache = counters.with_name(counters.name + ".daily")
    with cache.open("a+") as state:
        fcntl.flock(state, fcntl.LOCK_EX)
        state.seek(0)
        if raw := state.read():
            stamp, count = json.loads(raw)
            age = now - datetime.fromisoformat(stamp)
            retry = count is None and age > timedelta(hours=1)
            if age < timedelta(days=1) and not retry:
                if now < datetime.fromisoformat(stamp) or type(count) is not int or count < 0:
                    raise ValueError("Daily observation unavailable")
                return count

        def save(value: int | None) -> None:
            state.seek(0)
            state.truncate()
            json.dump([now.isoformat(), value], state)
            state.flush()
            os.fsync(state.fileno())

        save(None)
        with get_session_factory()() as db:
            overdue = erase(db, now)
        save(overdue)
        return overdue


def main() -> int:
    if os.getenv("OPS_WATCH") != "true":
        return 0
    try:
        # Keep the counters' observation time even when a separate check fails.
        path = Path(os.environ["OPS_COUNTERS"])
        counters = Counters.model_validate_json(path.read_text())
        try:
            overdue = daily(path, datetime.now(UTC))
        except Exception:
            overdue = None
        try:
            last = backup(archive_client(), os.environ["OPS_ARCHIVE_BUCKET"])
        except Exception:
            last = None
        sample = Sample(**counters.model_dump(), erase_overdue=overdue, backup_at=last)
        sys.stdout.write(sample.model_dump_json() + "\n")
        return 0
    except Exception:
        sys.stderr.write("Observation unavailable\n")
        return 1


if __name__ == "__main__":
    sys.exit(main())
