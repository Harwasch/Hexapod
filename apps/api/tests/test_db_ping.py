"""A pooled connection is checked before use only after it has sat idle."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import text

from app import db as database
from tests.conftest import TEST_DATABASE_URL


def test_only_an_idle_connection_is_pinged(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = database.get_engine.__wrapped__(TEST_DATABASE_URL, 1)
    clock = [100.0]
    monkeypatch.setattr("app.db.time.monotonic", lambda: clock[0])
    pings: list[Any] = []
    ping = engine.dialect.do_ping

    def counted(connection: Any) -> bool:
        pings.append(connection)
        return ping(connection)

    monkeypatch.setattr(engine.dialect, "do_ping", counted)

    def backend() -> int:
        with engine.connect() as connection:
            return int(connection.scalar(text("SELECT pg_backend_pid()")) or 0)

    try:
        first = backend()
        clock[0] += 5
        assert backend() == first and pings == []
        clock[0] += database.PING_AFTER_IDLE_S
        assert backend() == first and len(pings) == 1
        # The server drops it while it is idle: the next checkout gets a new one, no error.
        other = database.get_engine.__wrapped__(TEST_DATABASE_URL, 1)
        with other.connect() as connection:
            connection.execute(text("SELECT pg_terminate_backend(:pid)"), {"pid": first})
        other.dispose()
        clock[0] += database.PING_AFTER_IDLE_S
        assert backend() != first
    finally:
        engine.dispose()
