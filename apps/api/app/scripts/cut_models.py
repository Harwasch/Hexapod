"""Cut finished models into detail blocks that were published before builds did that.

    python -m app.scripts.cut_models --place <uuid>...           # dry run: lists, cuts nothing
    python -m app.scripts.cut_models --place <uuid>... --apply   # cuts and publishes
    python -m app.scripts.cut_models --place <uuid>... --undo    # takes them off (with --apply)

The cutting runs on Modal (`cut_model`, minutes on eight cores): this machine only reads the
model and stores the result. Each model is one transaction (`app.services.mesh_cut`), so a run
that stops part-way leaves the rest as they were, and running it again finishes them. No level
changes and nothing is deleted.
"""

from __future__ import annotations

import argparse
import sys
import uuid

from app.scripts.repaint_models import NEEDED_MB, available_mb, die_first
from app.services import mesh_cut, mesh_repaint
from app.services.errors import ConflictError

#: The last line of a run that finished, for a caller over SSH.
DONE = "CUT-MODELS-OK"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m app.scripts.cut_models",
        description="Cut finished models into detail blocks. A dry run unless --apply.",
    )
    parser.add_argument("--apply", action="store_true", help="cut and publish")
    parser.add_argument(
        "--place", action="append", type=uuid.UUID, required=True, help="a place (repeatable)"
    )
    parser.add_argument(
        "--undo", action="store_true", help="take the places' blocks off their models instead"
    )
    args = parser.parse_args(argv)
    from app.db import get_session_factory

    die_first()
    found = 0
    with get_session_factory()() as db:
        for place in mesh_repaint.places(db, args.place):
            if args.undo:
                for row in mesh_cut.undo(db, place, apply=args.apply):
                    found += 1
                    sys.stdout.write(f"place {place} {row.id} version {row.version} taken off\n")
                continue
            for level in mesh_cut.uncut(db, place):
                if (free := available_mb()) < NEEDED_MB:
                    raise SystemExit(f"only {free} MB of memory free, {NEEDED_MB} needed; stopped")
                try:
                    done = mesh_cut.cut(db, place, level, apply=args.apply)
                except ConflictError as error:
                    db.rollback()
                    sys.stdout.write(f"place {place} {level.id} left as it is: {error}\n")
                    continue
                if done is not None:
                    found += 1
                    sys.stdout.write(done.line() + "\n")
                    sys.stdout.flush()
    sys.stdout.write(
        f"{'taken off' if args.undo else 'cut'}: {found} model(s)\n"
        if args.apply
        else f"dry run: {found} model(s); nothing written\n"
    )
    sys.stdout.write(DONE + "\n")


if __name__ == "__main__":
    main()
