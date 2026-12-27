"""Take the orange patches out of finished models published before the build painted them.

    python -m app.scripts.repaint_models                  # dry run: lists, writes nothing
    python -m app.scripts.repaint_models --apply          # repairs every place's models
    python -m app.scripts.repaint_models --place <uuid>   # only that place (repeatable)
    python -m app.scripts.repaint_models --here           # paints on this machine

The painting runs on Modal (`paint_model`, about a cent a level): this machine only reads
the model and stores the result.

Each level is one transaction (`app.services.mesh_repaint`), so a run that stops part-way
leaves every model either as it was or repaired, and running it again finishes the rest.
Nothing is rebuilt and nothing is deleted. To undo one, publish the old version's file
again: the line printed for it names that version.
"""

from __future__ import annotations

import argparse
import sys
import uuid
from pathlib import Path

from app.services import mesh_repaint
from app.services.errors import ConflictError
from app.worker.pipeline_bridge import paint_gaps

#: The last line of a run that finished, for a caller over SSH.
DONE = "REPAINT-MODELS-OK"
#: Repairing a 98 MB level (1M triangles over six 4096 px pages, the largest seen is 71 MB)
#: takes 511 MB above the program itself. This runs beside the live API, so it stops rather
#: than push that machine out of memory.
NEEDED_MB = 700


def available_mb(meminfo: Path = Path("/proc/meminfo")) -> int:
    for line in meminfo.read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) // 1024
    raise RuntimeError("no MemAvailable in /proc/meminfo")


def die_first(score: Path = Path("/proc/self/oom_score_adj")) -> None:
    """If the machine runs out of memory after all, the kernel kills this, not the API."""
    score.write_text("1000")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m app.scripts.repaint_models",
        description="Take the orange patches out of finished models. A dry run unless --apply.",
    )
    parser.add_argument("--apply", action="store_true", help="publish the repaired models")
    parser.add_argument(
        "--place",
        action="append",
        type=uuid.UUID,
        default=[],
        help="only this place (repeatable); every place when left out",
    )
    parser.add_argument(
        "--here", action="store_true", help="paint on this machine instead of on Modal"
    )
    args = parser.parse_args(argv)
    paint = paint_gaps if args.here else mesh_repaint.paint_on_modal
    from app.db import get_session_factory

    die_first()
    found = 0
    with get_session_factory()() as db:
        for place in mesh_repaint.places(db, args.place):
            for level in mesh_repaint.models(db, place):
                if (free := available_mb()) < NEEDED_MB:
                    raise SystemExit(f"only {free} MB of memory free, {NEEDED_MB} needed; stopped")
                try:
                    done = mesh_repaint.repaint(db, place, level, apply=args.apply, paint=paint)
                except ConflictError as error:
                    db.rollback()
                    sys.stdout.write(f"place {place} {level.id} left as it is: {error}\n")
                    continue
                if done is not None:
                    found += 1
                    sys.stdout.write(done.line() + "\n")
                    sys.stdout.flush()
    sys.stdout.write(
        f"repainted {found} model level(s)\n"
        if args.apply
        else f"dry run: {found} model level(s) would be repainted; nothing written\n"
    )
    sys.stdout.write(DONE + "\n")


if __name__ == "__main__":
    main()
