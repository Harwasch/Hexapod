"""Purge places and visits soft-deleted more than seven days ago, and expire stale uploads.

Read-only unless --apply. Run from apps/api: `heavy uv run python -m app.scripts.purge_deleted`.
The API also runs this pass on its own every few hours (services/retention_schedule.py).
"""

import argparse
import json
import sys

from app.db import get_session_factory
from app.services import retention_schedule


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    with get_session_factory()() as db:
        counts = retention_schedule.sweep(db, retention_schedule.stores(), write=args.apply)
    if counts is None:
        sys.exit("another purge holds the lock; try again shortly")
    sys.stdout.write(json.dumps({**counts, "applied": args.apply}) + "\n")


if __name__ == "__main__":
    main()
