"""Replay completed erasures in quarantine before admitting any objects to fresh storage."""

import os
import sys
from datetime import timedelta
from pathlib import Path
from uuid import UUID

from sqlalchemy.orm import Session

from app.db import make_engine
from app.models.account import FOUNDER_ACCOUNT_ID, GUEST_ACCOUNT_ID, Account
from app.models.base import utcnow
from app.models.scene import Scene, SceneScan
from app.services import account_deletion, place_retention
from app.services.db_backup import direct_url
from app.storage.base import ObjectPage
from app.storage.null import NullStorage


class EmptyTarget(NullStorage):
    """The new recovery target starts empty. Never reach the source or archive."""

    def head_object(self, key: str) -> None:
        return None

    def list_objects(
        self, prefix: str, *, continuation_token: str | None = None, max_keys: int = 1000
    ) -> ObjectPage:
        return ObjectPage(())

    def abort_multipart(self, key: str, upload_id: str) -> None:
        pass


def replay(db: Session, ledger: str) -> None:
    now = utcnow()
    due = now - place_retention.RETENTION - timedelta(seconds=1)
    pending = set()
    for line in ledger.splitlines():
        kind, raw = line.split()
        key = UUID(raw)
        if kind == "account":
            if key in {FOUNDER_ACCOUNT_ID, GUEST_ACCOUNT_ID}:
                raise ValueError("Reserved account")
            if account := db.get(Account, key):
                account_deletion.request(db, key, due)
                account.deleted_at = due
        elif kind == "place":
            if scene := db.get(Scene, key):
                place_retention.delete_place(db, scene, due)
        elif kind == "scan":
            if scan := db.get(SceneScan, key):
                # An earlier snapshot can predate both the stop and completed erasure.
                scan.stopped_at = scan.stopped_at or now
                place_retention.delete_scan(db, scan, due)
        else:
            raise ValueError("Unknown erasure")
        pending.add((kind, key))
    if not pending:
        raise ValueError("Empty ledger")
    db.flush()
    counts = place_retention.purge(db, now, write=True, stores=[EmptyTarget()])
    if counts.get("waiting") or counts.get("objectsRemaining"):
        raise ValueError("Incomplete purge")
    db.flush()
    db.expire_all()
    for kind, key in pending:
        if kind == "account":
            row = db.get(Account, key)
            if row and (row.email or row.principal_id or row.name != "Deleted"):
                raise ValueError("Account recovery needs review")
        elif (kind == "place" and db.get(Scene, key) is not None) or (
            kind == "scan" and db.get(SceneScan, key) is not None
        ):
            raise ValueError("Incomplete erasure")


def main() -> int:
    if os.getenv("OPS_RESTORE_ERASURES") != "true":
        return 0
    ledger = Path(os.environ["RESTORE_LEDGER"]).read_text()
    engine = make_engine(
        direct_url(os.environ["RESTORE_DATABASE_URL"]).set(drivername="postgresql+psycopg")
    )
    try:
        with Session(engine) as db, db.begin():
            replay(db, ledger)
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        sys.exit("Erasure replay failed. Keep the restore isolated.")
