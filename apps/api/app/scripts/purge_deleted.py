"""Purge places and visits soft-deleted more than seven days ago, and expire stale uploads.

Read-only unless --apply. Run from apps/api: `heavy uv run python -m app.scripts.purge_deleted`.
No cron: the worker or an operator runs it.
"""

import argparse
import json
import sys

from app.db import get_session_factory
from app.services import captures, place_retention
from app.storage import get_public_storage
from app.storage.factory import get_storage


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    with get_session_factory()() as db:
        # Both buckets: a purged place's raw uploads are private, its published tiles public.
        stores = [get_storage()]
        public = get_public_storage()
        if public is not stores[0]:
            stores.append(public)
        counts = place_retention.purge(db, write=args.apply, stores=stores)
        if args.apply:
            db.commit()
            # Commits one locked batch. Needs the configured bucket to abort multiparts.
            counts["expiredUploads"] = captures.expire_stale_uploads(
                db, get_storage(), limit=10_000
            )
        else:
            db.rollback()
    sys.stdout.write(json.dumps({**counts, "applied": args.apply}) + "\n")


if __name__ == "__main__":
    main()
