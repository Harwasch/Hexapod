"""Recent sign-in with the hosted email code service."""

import json
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from tests.test_organization_rules import signed
from tests.test_organizations import V, login
from tests.test_organizations import api as api
from tests.test_organizations import sent as sent
from tests.test_team_exit import state


class Mail:
    def __init__(self) -> None:
        self.subject = uuid4().hex
        self.otp = str(100000 + uuid4().int % 900000)
        self.attempts = 0
        self.used = False
        self.ended = False
        self.status = 200
        self.token = uuid4().hex
        self.email = ""


@pytest.fixture
def mail(api: TestClient) -> Iterator[Mail]:
    service = Mail()
    settings = state(api).settings
    settings.customer_auth_audience = settings.customer_auth_issuer

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            pass

        def do_POST(self) -> None:
            assert self.headers["Origin"] == settings.public_web_base
            if self.path == "/auth/sign-out":
                service.ended = self.headers["Cookie"] == "session=" + service.token
                self.send_response(200)
                self.end_headers()
                return
            assert self.path == "/auth/sign-in/email-otp"
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert set(data) == {"email", "otp"}
            service.email = data["email"]
            code = service.status
            body: dict[str, object] = {}
            if service.attempts >= 3 and not service.used:
                service.used = True
                code = 403
                body = {"code": "TOO_MANY_ATTEMPTS"}
            elif service.used or data["otp"] != service.otp:
                code = 400
                if not service.used:
                    service.attempts += 1
                body = {"code": "INVALID_OTP"}
            elif code == 200:
                service.used = True
                body = {"token": service.token, "user": {"id": service.subject}}
            self.send_response(code)
            if code == 200:
                self.send_header("Set-Cookie", "session=" + service.token + "; Path=/; HttpOnly")
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        settings.customer_auth_base_url = f"http://127.0.0.1:{server.server_port}/auth"
        worker = Thread(target=server.serve_forever, args=(0.02,))
        worker.start()
        try:
            yield service
        finally:
            server.shutdown()
            worker.join()


def test_verified_action(api: TestClient, mail: Mail, monkeypatch: pytest.MonkeyPatch) -> None:
    login(api, "a", subject=mail.subject)
    h = signed("a", mail.subject)
    path = V + "/me/verify"
    r = api.post(path, headers=h, json={"action": "new_team", "otp": mail.otp})
    assert r.status_code == 200
    assert mail.ended and mail.email == "a@example.com"
    assert set(r.json()) == {"proof"} and "set-cookie" not in r.headers
    assert mail.token not in r.text and mail.otp != r.json()["proof"]
    assert (
        api.post(path, headers=h, json={"action": "new_team", "otp": mail.otp}).status_code == 422
    )
    proof = r.json()["proof"]

    def create(headers: dict[str, str], value: str) -> int:
        return api.post(
            V + "/organizations",
            headers=headers | {"X-Sign-In-Proof": value},
            json={"name": "Team"},
        ).status_code

    assert create(h, proof + "a") == 403
    other = uuid4().hex
    login(api, "a", subject=other)
    assert create(signed("a", other), proof) == 403
    from app.services import recent_signin

    with monkeypatch.context() as patch:
        patch.setattr(recent_signin, "now", lambda: int(proof.split(".")[0]) + 300)
        assert create(h, proof) == 403
    assert create(h, proof) == 200


def test_verify_attempts(api: TestClient, mail: Mail) -> None:
    h = login(api, "a")
    path = V + "/me/verify"
    for expected in (422, 422, 422, 403, 422, 429):
        r = api.post(path, headers=h, json={"action": "new_team", "otp": "000000"})
        assert r.status_code == expected
    assert (
        api.post(
            path, headers=login(api, "a"), json={"action": "new_team", "otp": mail.otp}
        ).status_code
        == 429
    )
    assert mail.attempts == 3


def test_verified_address(api: TestClient, mail: Mail) -> None:
    h = login(api, "a", verified=False)
    path = V + "/me/verify"
    r = api.post(path, headers=h, json={"action": "new_team", "otp": mail.otp})
    assert r.status_code == 403 and "Verify" in r.text
    assert not mail.email
    assert (
        api.post(
            path, headers=h, json={"action": "new_team", "otp": mail.otp, "email": "a"}
        ).status_code
        == 422
    )
    r = api.post(path, headers=login(api, "b"), json={"action": "new_team", "otp": mail.otp})
    assert r.status_code == 403 and mail.ended


@pytest.mark.parametrize("status", [302, 429, 500])
def test_service_response(api: TestClient, mail: Mail, status: int) -> None:
    mail.status = status
    r = api.post(
        V + "/me/verify", headers=login(api, "a"), json={"action": "new_team", "otp": mail.otp}
    )
    assert r.status_code == (429 if status == 429 else 503)


@pytest.mark.parametrize("remove", [True, False])
def test_owner_change(api: TestClient, mail: Mail, sent: list[str], remove: bool) -> None:
    from tests.test_organizations import profile, team
    from tests.test_team_exit import join

    a = team(api, login(api, "a", subject=mail.subject))
    b = join(api, sent, a, "b", "owner")
    h = signed("a", mail.subject) | {"X-Organization": a["X-Organization"]}
    path = V + "/memberships/" + profile(api, b)["id"]

    def change(headers: dict[str, str]) -> int:
        if remove:
            return api.delete(path, headers=headers).status_code
        return api.patch(path, headers=headers, json={"role": "admin"}).status_code

    assert change(h) == 403
    proof = api.post(
        V + "/me/verify", headers=h, json={"action": "member_change", "otp": mail.otp}
    ).json()["proof"]
    assert change(h | {"X-Sign-In-Proof": proof}) in (200, 204)


def challenge(api: TestClient, mail: Mail, action: str) -> dict[str, str]:
    h = signed("a", mail.subject)
    response = api.post(V + "/me/verify", headers=h, json={"action": action, "otp": mail.otp})
    assert response.status_code == 200
    return h | {"X-Sign-In-Proof": response.json()["proof"]}


def test_once(api: TestClient, mail: Mail) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    login(api, "a", subject=mail.subject)
    h = challenge(api, mail, "new_team")
    start = Barrier(2)

    def use(_: int) -> int:
        start.wait(timeout=10)
        return api.post(V + "/organizations", headers=h, json={"name": "Team"}).status_code

    with ThreadPoolExecutor(2) as workers:
        assert sorted(workers.map(use, range(2))) == [200, 403]


def test_purpose_and_rollback(api: TestClient, mail: Mail, sent: list[str]) -> None:
    from tests.test_organizations import profile, team
    from tests.test_team_exit import join

    a = team(api, login(api, "a", subject=mail.subject))
    b = join(api, sent, a, "b", "viewer")
    h = challenge(api, mail, "transfer") | {"X-Organization": a["X-Organization"]}
    assert api.delete(V + "/me", headers=h).status_code == 403
    assert api.delete(V + "/organization", headers=h).status_code == 403
    assert api.post(V + "/organizations", headers=h, json={"name": "Team"}).status_code == 403
    path = V + "/organization/transfer"
    assert api.post(path, headers=h, json={"personId": str(uuid4())}).status_code == 404
    assert api.post(path, headers=h, json={"personId": profile(api, b)["id"]}).is_success


def test_decisions_keep_proof(api: TestClient, mail: Mail, sent: list[str]) -> None:
    from tests.test_organizations import profile
    from tests.test_team_exit import join

    a = login(api, "a", subject=mail.subject)
    join(api, sent, a, "b", "viewer")
    home = profile(api, a)["homeOrganizationId"]
    h = challenge(api, mail, "delete_account") | {"X-Organization": home}
    assert api.delete(V + "/me", headers=h).status_code == 409
    assert (
        api.request(
            "DELETE",
            V + "/me",
            headers=h,
            json={"teams": [{"organizationId": home, "action": "delete"}]},
        ).status_code
        == 202
    )


def test_verify_logs() -> None:
    from app.observability import Redactor, _redact_event

    secret = uuid4().hex
    event = {
        "request": {"headers": {"X-Sign-In-Proof": secret, "Cookie": secret}},
        "exception": {"values": [{"value": "otp=" + secret}]},
        "breadcrumbs": [
            {"data": {"response": {"Set-Cookie": secret}, "otp": secret, "token": secret}}
        ],
    }
    assert secret not in json.dumps(_redact_event(event, Redactor()))
    event2 = {
        "logentry": {"message": "otp=%s", "params": [secret]},
        "breadcrumbs": [{"data": {"headers": [["Cookie", secret]]}}],
    }
    assert secret not in json.dumps(_redact_event(event2, Redactor()))
    assert secret not in Redactor()("POST /api/v1/me/verify?otp=" + secret + " HTTP/1.1")


def test_proof_retention(db: Session, engine: Engine) -> None:
    import time
    from pathlib import Path

    from app.services import recent_signin, retention_schedule

    digest = uuid4().bytes + uuid4().bytes
    receipt = recent_signin.Receipt(digest, int(time.time()) + 300)
    with engine.connect() as conn, Session(conn) as runtime:
        conn.exec_driver_sql(Path("scripts/audit_roles.sql").read_text())
        conn.exec_driver_sql("SET LOCAL ROLE teloverse_app")
        assert recent_signin.consume(runtime, receipt)
        assert not recent_signin.consume(runtime, receipt)
        recent_signin.expire(runtime)
        assert not recent_signin.consume(runtime, receipt)
    assert recent_signin.consume(db, receipt)
    db.rollback()
    assert recent_signin.consume(db, receipt)
    db.execute(text("UPDATE spent_signins SET expires_at=now() WHERE digest=:d"), {"d": digest})
    assert retention_schedule.sweep(db, [], write=True)
    assert not db.scalar(text("SELECT 1 FROM spent_signins WHERE digest=:d"), {"d": digest})


def test_proof_attempts(api: TestClient, mail: Mail) -> None:
    login(api, "a", subject=mail.subject)
    h = signed("a", mail.subject) | {"X-Sign-In-Proof": uuid4().hex}
    for status in [403] * 12 + [429]:
        assert (
            api.post(V + "/organizations", headers=h, json={"name": "Team"}).status_code == status
        )


def test_proof_off() -> None:
    from fastapi import Request

    from app.config import Settings
    from app.main import create_app
    from app.services import recent_signin

    settings = Settings(_env_file=None, organizations=False, api_write_token=uuid4().hex)
    app = create_app(settings)
    assert V + "/me/verify" not in app.openapi()["paths"]
    person = uuid4()
    value = recent_signin.proof(settings.api_write_token or "", "person", person, "new_team")
    request = Request(
        {
            "type": "http",
            "app": app,
            "headers": [(b"x-sign-in-proof", value.encode())],
            "path": V + "/organizations",
            "method": "POST",
        }
    )
    assert recent_signin.verified(settings, "person", person, request) is None


def test_delete_team_proof(api: TestClient, mail: Mail) -> None:
    from tests.test_organizations import team

    owner = login(api, "a", subject=mail.subject)
    first = team(api, owner)
    second = team(api, owner)
    h = challenge(api, mail, "delete_team")

    def remove(target: dict[str, str]) -> int:
        return api.delete(V + "/organization", headers=target | h).status_code

    assert remove(first) == 202
    assert remove(second) == 403
