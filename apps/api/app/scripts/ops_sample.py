"""Combine a read-only database and archive check with aggregated service counters."""

import os
import sys
from datetime import UTC, datetime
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


def main() -> int:
    if os.getenv("OPS_WATCH") != "true":
        return 0
    try:
        # Refuse partial samples and preserve the counters' original observation time.
        raw = Path(os.environ["OPS_COUNTERS"]).read_text()
        with get_session_factory()() as db:
            overdue = erase(db, datetime.now(UTC))
        last = backup(archive_client(), os.environ["OPS_ARCHIVE_BUCKET"])
        counters = Counters.model_validate_json(raw)
        sample = Sample(**counters.model_dump(), erase_overdue=overdue, backup_at=last)
        sys.stdout.write(sample.model_dump_json() + "\n")
        return 0
    except Exception:
        sys.stderr.write("Observation unavailable\n")
        return 1


if __name__ == "__main__":
    sys.exit(main())
