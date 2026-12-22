"""Mirror visits that older machines wrote to the pre-0043 scene columns.

The `scenes_legacy_sync` trigger (migration 0043) already does this as each
old write happens. This re-applies it idempotently, filling only what a visit
is missing, for example after a trigger warning. Safe to re-run at any time.
Run from apps/api: `uv run python -m app.scripts.reconcile_legacy_scans`.
"""

import json
import sys

from sqlalchemy import text

from app.db import get_session_factory


def main() -> None:
    with get_session_factory()() as db:
        made = db.scalar(text("SELECT hex_reconcile_legacy_scans()"))
        db.commit()
    sys.stdout.write(json.dumps({"createdVisits": made}) + "\n")


if __name__ == "__main__":
    main()
