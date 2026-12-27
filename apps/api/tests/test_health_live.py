import asyncio
from contextlib import nullcontext
from unittest.mock import Mock

import httpx
import pytest
from sqlalchemy import Engine

from app.api.deps import _db
from app.main import create_app


@pytest.mark.parametrize("path", ["/healthz", "/api/v1/health/live"])
def test_liveness_never_opens_database(monkeypatch: pytest.MonkeyPatch, path: str) -> None:
    connect = Mock(side_effect=AssertionError("liveness connected to the database"))
    monkeypatch.setattr(Engine, "connect", connect)
    app = create_app()

    def unavailable() -> None:
        raise AssertionError("liveness requested a database session")

    app.dependency_overrides[_db] = unavailable

    async def request() -> httpx.Response:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            return await client.get(path)

    response = asyncio.run(request())
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": app.version}
    connect.assert_not_called()


def test_phone_lock_retries_only_a_dropped_first_statement() -> None:
    from uuid import uuid4

    from sqlalchemy.exc import OperationalError

    from app.api.v1.places import lock_scan

    db = Mock()
    db.in_transaction.return_value = False
    dropped = OperationalError("lock", {}, Exception(), connection_invalidated=True)
    db.execute.side_effect = [dropped, None]
    lock_scan(db, uuid4())
    db.rollback.assert_called_once()
    assert db.execute.call_count == 2
    db.execute.side_effect = OperationalError("lock", {}, Exception())
    with pytest.raises(OperationalError):
        lock_scan(db, uuid4())
    assert db.execute.call_count == 3


def test_warmup_initializes_codecs_and_pool(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.main import warm_admission

    factory = Mock()
    monkeypatch.setattr("app.main.get_session_factory", lambda: factory)
    db = Mock()

    factory.return_value = nullcontext(db)
    warm_admission()
    db.execute.assert_called_once()
    assert "ST_DWithin" in str(db.execute.call_args.args[0])


def test_database_connections_have_a_connect_timeout() -> None:
    """A cold or unreachable database must not hang startup warm-up forever."""
    from app.config import get_settings
    from app.db import get_engine

    engine = get_engine("postgresql+psycopg://user@db.invalid/twin", pool_size=1)
    assert engine.url.query["connect_timeout"] == str(get_settings().database_connect_timeout_s)
    explicit = get_engine("postgresql+psycopg://user@db.invalid/twin?connect_timeout=3")
    assert explicit.url.query["connect_timeout"] == "3"
