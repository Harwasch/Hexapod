from datetime import timedelta
from pathlib import Path
from unittest.mock import MagicMock, Mock

import httpx
import pytest
from fastapi.testclient import TestClient
from psycopg import errors
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.scripts import ops_sample, ops_watch
from tests.test_ops_watch import NOW
from tests.test_phone import client as client


def test_live(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPS_API", "https://example.com/")
    probe = Mock(return_value=httpx.Response(200, json={"status": "ok"}))
    monkeypatch.setattr(httpx, "get", probe)
    assert ops_watch.healthy()
    probe.assert_called_once_with("https://example.com/api/v1/health/live", timeout=10)
    probe.return_value = httpx.Response(200, json={"status": "down"})
    assert not ops_watch.healthy()


def test_daily(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    query = Mock(side_effect=[1, ValueError(), 0])
    monkeypatch.setattr(ops_sample, "erase", query)
    monkeypatch.setattr(ops_sample, "get_session_factory", MagicMock())
    cache = tmp_path / "counts"
    assert ops_sample.daily(cache, NOW) == 1
    assert ops_sample.daily(cache, NOW + timedelta(hours=23)) == 1 and query.call_count == 1
    with pytest.raises(ValueError):
        ops_sample.daily(cache, NOW + timedelta(days=1))
    with pytest.raises(ValueError):
        ops_sample.daily(cache, NOW + timedelta(hours=25))
    assert query.call_count == 2
    assert ops_sample.daily(cache, NOW + timedelta(days=2)) == 0


@pytest.mark.parametrize(
    "error", [errors.DeadlockDetected, errors.QueryCanceled, errors.SerializationFailure]
)
def test_statement(
    client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch, error: type[Exception]
) -> None:
    client.app.state.settings.database_outages = True  # type: ignore[attr-defined]
    failure = OperationalError("select 1", {}, error("private"))
    monkeypatch.setattr(db, "execute", Mock(side_effect=failure))
    with pytest.raises(OperationalError):
        client.get("/api/v1/health")


def test_connection(
    client: TestClient,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client.app.state.settings.database_outages = True  # type: ignore[attr-defined]
    for error in [errors.ConnectionFailure, errors.AdminShutdown, errors.TooManyConnections]:
        failure = OperationalError("select 1", {}, error("private"))
        monkeypatch.setattr(db, "execute", Mock(side_effect=failure))
        assert client.get("/api/v1/health").status_code == 503
        assert "Database unavailable: " + error.__name__ in caplog.messages
        assert "private" not in caplog.text
