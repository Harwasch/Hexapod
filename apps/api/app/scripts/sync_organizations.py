"""Compare legacy sign-ins with organization memberships. Defaults to dry run."""

import argparse
import sys

from app.config import get_settings
from app.db import get_session_factory
from app.services.organizations import SyncReport, check_sync, sync


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    settings = get_settings()
    with get_session_factory()() as db:
        report = SyncReport()
        count = sync(db, settings, write=args.apply, report=report)
        if args.apply:
            check_sync(db, settings)
            db.commit()
        count -= report.unbound
        sys.stdout.write(f"Unbound keys: {report.unbound}\n")
        sys.stdout.write(f"Legacy bindings {'updated' if args.apply else 'pending'}: {count}\n")


if __name__ == "__main__":
    main()
