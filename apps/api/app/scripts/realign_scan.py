"""Line one finished scan up with its place's other scans, with time to finish.

    python -m app.scripts.realign_scan --scan <uuid>           # dry run: compares only
    python -m app.scripts.realign_scan --scan <uuid> --apply   # links and moves it

The same comparison every finished build ends with (`place_graph.realign_capture`), for a
scan whose own run was cut short, or whose link was made before its path was put right:
pairs already linked are measured again. The dry run says how far it would go. To undo a move:
POST /places/{id}/placements/{batch}/undo, with the batch this prints.

It takes and prints scan ids, never upload ids: the workflow log is public, and under
SCAN_LOCKDOWN=compat an exact upload id opens that upload.
"""

from __future__ import annotations

import argparse
import math
import os
import sys
import time
import uuid

from app.db import get_session_factory
from app.models.scene import SceneScan
from app.scripts.repaint_models import die_first
from app.services import place_graph
from app.services.relocalize import matrix

#: The last line of a run that finished, for a caller over SSH.
DONE = "REALIGN-SCAN-OK"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m app.scripts.realign_scan")
    parser.add_argument("--scan", action="append", type=uuid.UUID, required=True)
    parser.add_argument("--apply", action="store_true", help="link and move the scan")
    args = parser.parse_args(argv)
    # It runs beside the live API: last in line for the processor, first to go for memory.
    os.nice(19)
    die_first()
    say = sys.stdout.write
    with get_session_factory()() as db:
        for key in args.scan:
            scan = db.get(SceneScan, key)
            if scan is None or scan.deleted_at or scan.stopped_at is None:
                raise SystemExit(f"{key}: no finished scan")
            place = scan.scene_id
            db.rollback()
            began = time.monotonic()
            plan = place_graph.compare(
                db, place, key, budget_s=place_graph.BUILT_BUDGET_S, again=True
            )
            scans = {x.id: x for x in place_graph.place_scans(db, place)}
            asks = [
                (
                    c.other,
                    *place_graph.offset(scans[key], scans, c.other, c.relative),
                    matrix(scans[c.other].pose) @ c.relative,
                )
                for c in plan.candidates
                if key in scans and c.other in scans
            ]
            db.rollback()
            say(f"{key}: compared in {time.monotonic() - began:.0f} s\n")
            for one in plan.tried:
                say(f"  with {one['scanId']}: fits={one['automatic']} {one['stats']}\n")
            for other, metres, degrees, stand in asks:
                say(f"  to line up with {other}: {metres:.3f} m, {degrees:.2f} deg\n")
                x, y, z = stand[:3, 3]
                turn = math.degrees(place_graph.yaw(stand))
                say(f"    standing at {x:.4f} {y:.4f} {z:.4f}, heading {turn:+.3f} deg\n")
            if not args.apply:
                continue
            summary = place_graph.apply_plan(db, plan)
            db.commit()
            say(f"  moved {len(summary['moves'])}, batch {summary['batch']}\n")
            if plan.held_by_cameras:
                say("  held: fixed cameras were placed after this scan began\n")
    say(DONE + "\n")


if __name__ == "__main__":
    main()
