"""Small independently retryable PostgreSQL operations for account upgrades."""

import time
from collections.abc import Callable

from alembic.util import CommandError
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from alembic import op

_PAUSED = "Account upgrade paused. A query or backup is using the database. Retry when it finishes."
_CONTENTION = {"55P03", "40P01"}


def boundary() -> None:
    # A caller supplying its own transaction owns its commit. Alembic deployments
    # use autocommit_block to finish just the previous unit, including its stamp.
    if op.get_context().config is not None:
        with op.get_context().autocommit_block():
            pass


def step(run: Callable[[], None], *locks: str) -> None:
    """Acquire the whole lock set or release it before sleeping."""
    if op.get_context().as_sql:
        run()
        return
    deadline = time.monotonic() + 3
    db = op.get_bind()
    while True:
        try:
            with db.begin_nested():
                op.execute("SET LOCAL lock_timeout = '50ms'")
                for targets in locks:
                    op.execute(f"LOCK TABLE {targets} MODE NOWAIT")
                run()
            return
        except DBAPIError as error:
            if getattr(error.orig, "sqlstate", None) not in _CONTENTION:
                raise
            if time.monotonic() >= deadline:
                raise CommandError(_PAUSED) from None
            time.sleep(0.1)


def index(sql: str) -> None:
    """Recover an interrupted concurrent build. Only fixed migration SQL is accepted."""
    if op.get_context().config is None:
        op.execute(sql)
        return
    name = sql.split("INDEX ", 1)[1].split()[0]
    try:
        with op.get_context().autocommit_block():
            if not op.get_context().as_sql and op.get_bind().scalar(
                text("SELECT NOT indisvalid FROM pg_index WHERE indexrelid=to_regclass(:name)"),
                {"name": name},
            ):
                op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
            op.execute(sql.replace("INDEX ", "INDEX CONCURRENTLY IF NOT EXISTS ", 1))
    except DBAPIError as error:
        # Even a snapshot on a different table can delay the final index phase.
        # The next invocation repairs any incomplete build in autocommit mode.
        if getattr(error.orig, "sqlstate", None) in _CONTENTION:
            raise CommandError(_PAUSED) from None
        raise
