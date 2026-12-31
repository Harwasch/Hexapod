"""Add the photos a scan lost while it was recorded, from its upload.

    python -m app.scripts.fill_photos --scan <uuid>           # dry run
    python -m app.scripts.fill_photos --scan <uuid> --apply   # queues the CPU photo pass

For a scan finished before builds did this themselves (`scan_build.fill_photos`). The
worker adds the photos and lines the scan up with its place again. No GPU. To undo:
`python -m app.scripts.fullres_photo --scene <place> --scan <scan> --undo --apply`; a move
has its own undo (app/scripts/realign_scan.py).

It takes and prints scan ids, never upload ids: the workflow log is public.
"""

from __future__ import annotations

import argparse
import sys
import uuid

from app.db import get_session_factory
from app.models.scene import SceneScan
from app.services import audit, scan_build, worker_wake

#: The last line of a run that finished, for a caller over SSH.
DONE = "FILL-PHOTOS-OK"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m app.scripts.fill_photos")
    parser.add_argument("--scan", action="append", type=uuid.UUID, required=True)
    parser.add_argument("--apply", action="store_true", help="queue the photo pass")
    args = parser.parse_args(argv)
    woke = False
    with get_session_factory()() as db:
        if audit.enabled(db):
            db.info["audit"] = {"actor_kind": "staff"}
        for key in args.scan:
            scan = db.get(SceneScan, key)
            if scan is None or scan.deleted_at or scan.capture_id is None:
                raise SystemExit(f"{key}: no uploaded scan")
            if audit.enabled(db) and not scan_build.active_scan_owner(db, scan, scan.capture_id):
                raise SystemExit(f"{key}: no uploaded scan")
            if not scan_build.needs_photos(db, scan):
                sys.stdout.write(f"{key}: has its photos\n")
            elif not args.apply:
                sys.stdout.write(f"{key}: needs photos, would queue\n")
            else:
                queued = scan_build.fill_photos(db, scan.capture_id)
                sys.stdout.write(f"{key}: {'queued' if queued else 'not queued'}\n")
                woke |= queued
    if woke:
        worker_wake.after_enqueue()
    sys.stdout.write(DONE + "\n")


if __name__ == "__main__":
    main()
