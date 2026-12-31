from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import InterfaceError, OperationalError, TimeoutError
from sqlalchemy.orm import Session

from app.api.deps import _db
from app.config import Settings
from app.main import create_app
from tests.test_phone import PHONE
from tests.test_phone import client as client
from tests.test_phone_app_access import BUNDLE

REPORT = "/api/v1/csp-report"


def test_defaults() -> None:
    s = Settings(_env_file=None)
    assert not s.csp_reports and not s.database_outages
    app = create_app(s)
    app.dependency_overrides[_db] = lambda: Mock(
        execute=Mock(side_effect=TimeoutError()), scalars=Mock(side_effect=TimeoutError())
    )
    with TestClient(app) as http:
        assert http.post(REPORT).status_code == 404
        assert http.get("/api/v1/health").json()["status"] == "degraded"
        with pytest.raises(TimeoutError):
            http.get("/api/v1/captures")


def test_reports(caplog: pytest.LogCaptureFixture) -> None:
    app = create_app(Settings(_env_file=None, csp_reports=True))
    body = b'{"csp-report":{"document-uri":"https://example.com/personal-data"}}'
    with TestClient(app) as http:
        assert http.get(REPORT).status_code == 404
        assert (
            http.post(REPORT, content=b"x", headers={"Content-Length": "8193"}).status_code == 413
        )
        assert (
            http.post(REPORT, content=b"x" * 8193, headers={"Content-Length": "8"}).status_code
            == 413
        )
        assert http.post(REPORT, content=iter([b"x"])).status_code == 411
        with caplog.at_level("INFO", logger="twin.api"):
            for _ in range(17):
                r = http.post(REPORT, content=body)
                assert r.status_code == 204 and not r.content
            assert "personal-data" not in caplog.text
            assert [
                r.getMessage() for r in caplog.records if r.name == "twin.api" and "CSP" in r.msg
            ] == ["CSP violation"] * 17
        r = http.post(REPORT, content=body)
        assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0


@pytest.mark.parametrize(
    "failure",
    [OperationalError("", {}, Exception()), InterfaceError("", {}, Exception()), TimeoutError()],
)
def test_phone_resume(
    client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch, failure: Exception
) -> None:
    client.app.state.settings.database_outages = True  # type: ignore[attr-defined]
    path = f"/api/v1/captures/bundles/{uuid4()}"
    with monkeypatch.context() as patch:
        patch.setattr(db, "execute", Mock(side_effect=failure))
        for r in (client.put(path, headers=PHONE, json=BUNDLE), client.get("/api/v1/health")):
            assert r.status_code == 503
            assert r.headers["Retry-After"] == "60" and r.headers["Cache-Control"] == "no-store"
            assert r.json() == {
                "title": "Temporarily unavailable",
                "status": 503,
                "code": "database_unavailable",
            }
        assert client.get("/healthz").is_success
    first = client.put(path, headers=PHONE, json=BUNDLE)
    assert first.status_code == 200
    assert client.put(path, headers=PHONE, json=BUNDLE).json()["id"] == first.json()["id"]


def test_cold_start(monkeypatch: pytest.MonkeyPatch) -> None:
    app = create_app(Settings(_env_file=None, organizations=True, database_outages=True))
    check = Mock(side_effect=[TimeoutError(), TimeoutError(), None])
    monkeypatch.setattr("app.services.organizations.check_sync", check)
    with TestClient(app) as http:
        assert http.get("/healthz").is_success
        assert http.get("/api/v1/openapi.json").status_code == 503
        assert http.get("/api/v1/openapi.json").status_code == 200
        assert check.call_count == 3


def test_docs_headers() -> None:
    import base64
    import hashlib
    import re

    for mode in ("off", "report", "enforce"):
        settings = Settings(_env_file=None)
        if mode != "off":
            settings.docs_csp = mode
        with TestClient(create_app(settings)) as http:
            for path in ("/api/v1/docs", "/docs/oauth2-redirect"):
                r = http.get(path)
                names = [name for name in r.headers if name.startswith("content-security-policy")]
                if mode == "off":
                    assert not names
                    continue
                assert names == [
                    "content-security-policy-report-only"
                    if mode == "report"
                    else "content-security-policy"
                ]
                policy = r.headers[names[0]]
                assert "default-src 'none'" in policy and "report-uri /api/v1/csp-report" in policy
                (script,) = re.findall("<script>(.*?)</script>", r.text, re.S)
                assert base64.b64encode(hashlib.sha256(script.encode()).digest()).decode() in policy


def test_startup_recovery_does_not_queue_probes(monkeypatch: pytest.MonkeyPatch) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    ready = Event()
    release = Event()
    calls = 0

    def check(*args: object) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise TimeoutError()
        ready.set()
        release.wait(3)

    monkeypatch.setattr("app.services.organizations.check_sync", check)
    app = create_app(Settings(_env_file=None, organizations=True, database_outages=True))
    with TestClient(app) as http, ThreadPoolExecutor(1) as workers:
        first = workers.submit(http.get, "/api/v1/openapi.json")
        assert ready.wait(5)
        try:
            assert http.get("/api/v1/openapi.json").status_code == 503
        finally:
            release.set()
        assert first.result().status_code == 200
        assert calls == 2


def test_default_startup_preserves_error(monkeypatch: pytest.MonkeyPatch) -> None:
    app = create_app(Settings(_env_file=None, organizations=True))
    monkeypatch.setattr("app.services.organizations.check_sync", Mock(side_effect=TimeoutError()))
    with pytest.raises(TimeoutError), TestClient(app):
        pass
