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
    with pytest.raises(ValueError):
        ops_sample.daily(cache, NOW - timedelta(minutes=1))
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


def test_startup_query(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import Settings
    from app.main import create_app

    app = create_app(Settings(_env_file=None, organizations=True, database_outages=True))
    failure = OperationalError("select 1", {}, errors.DeadlockDetected("sample"))
    monkeypatch.setattr("app.services.organizations.check_sync", Mock(side_effect=failure))
    with pytest.raises(OperationalError), TestClient(app):
        pytest.fail("Startup must surface statement errors")


def test_classify() -> None:
    from app.main import connection_failure

    assert not connection_failure(OperationalError("select 1", {}, Exception()))
    assert connection_failure(
        OperationalError("select 1", {}, Exception(), connection_invalidated=True)
    )
    for reason in [
        errors.AdminShutdown,
        errors.CrashShutdown,
        errors.CannotConnectNow,
        errors.TooManyConnections,
    ]:
        assert connection_failure(OperationalError("select 1", {}, reason()))


def test_concurrent_samples(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    entered, release = Event(), Event()

    def read(*args: object) -> int:
        entered.set()
        assert release.wait(3)
        return 3

    query = Mock(side_effect=read)
    monkeypatch.setattr(ops_sample, "erase", query)
    monkeypatch.setattr(ops_sample, "get_session_factory", MagicMock())
    with ThreadPoolExecutor(2) as workers:
        first = workers.submit(ops_sample.daily, tmp_path / "counts", NOW)
        assert entered.wait(3)
        second = workers.submit(ops_sample.daily, tmp_path / "counts", NOW)
        try:
            with pytest.raises(TimeoutError):
                second.result(timeout=0.1)
        finally:
            release.set()
        assert first.result() == second.result() == 3
        query.assert_called_once()


def test_partial_sample(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "counters"
    path.write_text(
        ops_watch.Counters(
            sampled_at=NOW, webhook_failures=1, signins=7, previous=1
        ).model_dump_json()
    )
    monkeypatch.setenv("OPS_WATCH", "true")
    monkeypatch.setenv("OPS_COUNTERS", str(path))
    monkeypatch.setenv("OPS_ARCHIVE_BUCKET", "sample")
    monkeypatch.setattr(ops_sample, "get_session_factory", MagicMock())
    monkeypatch.setattr(ops_sample, "archive_client", Mock())
    monkeypatch.setattr(ops_sample, "backup", Mock(side_effect=ValueError("private")))
    query = Mock(side_effect=[ValueError("private"), 1])
    monkeypatch.setattr(ops_sample, "erase", query)
    clock = Mock(wraps=ops_sample.datetime)
    monkeypatch.setattr(ops_sample, "datetime", clock)
    for minutes in (0, 59, 61, 65):
        clock.now.return_value = NOW + timedelta(minutes=minutes)
        assert ops_sample.main() == 0
        out, err = capsys.readouterr()
        assert "private" not in out + err
        sample = ops_watch.Sample.model_validate_json(out)
        assert ops_watch.signals(sample, NOW) == [
            "erase-unknown" if minutes < 60 else "erase-overdue",
            "backup-overdue",
            "webhook-failures",
            "sign-in-rise",
        ]
        assert query.call_count == (1 if minutes < 60 else 2)
