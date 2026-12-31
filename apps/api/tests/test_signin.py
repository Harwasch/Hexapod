"""The token identifies a login. PostgreSQL decides what remains available."""

import time
from collections.abc import Iterator
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.api.deps import _db
from app.config import AuthIssuer, Settings
from app.main import create_app
from app.services import customer_auth
from app.services.errors import UnauthorizedError
from tests.test_scan_lockdown import ORIGIN, _Jwks, bearer, token

SITE = "https://app.example.com"
ME = "/api/v1/me"
HOST = {
    "issuer": SITE,
    "audience": SITE,
    "jwks": SITE + "/auth/.well-known/jwks.json",
    "hosted": True,
}
OLD = {"issuer": ORIGIN, "audience": ORIGIN, "jwks": ORIGIN + "/.well-known/jwks.json"}


def config(on: bool = True) -> Settings:
    return Settings(
        _env_file=None,
        organizations=True,
        auth_self_hosted=on,
        customer_auth_base_url=ORIGIN,
        auth_issuers=[AuthIssuer.model_validate(HOST), AuthIssuer.model_validate(OLD)],
        api_warm_start=False,
        api_write_token=uuid4().hex,
        sso=True,
    )


def test_switch_selects_only_configured_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []

    def keys(url: str) -> _Jwks:
        calls.append(url)
        return _Jwks()

    monkeypatch.setattr(customer_auth, "_jwks", keys)
    old = token("person")
    hosted = token("person", iss=SITE, aud=SITE, sid="a", email="sample@example.com")
    assert customer_auth.claims_of(old, config(False)) == customer_auth.claims_of(old, config())
    with pytest.raises(UnauthorizedError):
        customer_auth.claims_of(hosted, config(False))
    assert customer_auth.claims_of(hosted, config())["sub"] == "person"
    assert calls == [OLD["jwks"]] * 3 + [HOST["jwks"]]
    for claims in [
        {"iss": "https://unknown.example.com"},
        {"aud": ORIGIN},
        {"sid": None},
        {"exp": int(time.time()) + 3600},
        {"emailVerified": "true"},
    ]:
        with pytest.raises(UnauthorizedError):
            customer_auth.claims_of(
                token(
                    "person",
                    email="a@example.com",
                    **({"iss": SITE, "aud": SITE, "sid": "a"} | claims),
                ),
                config(),
            )
    assert len(calls) == 8


@pytest.fixture
def api(engine: Engine, db: Session, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    app = create_app(config())
    monkeypatch.setattr(customer_auth, "_jwks", lambda url: _Jwks())

    def session() -> Iterator[Session]:
        with Session(engine, expire_on_commit=False) as made:
            yield made

    app.dependency_overrides[_db] = session
    with TestClient(app) as client:
        yield client


def test_live_session_alias_deletion_and_policy(api: TestClient, db: Session) -> None:
    subject = uuid4().hex
    sid = uuid4().hex
    h = bearer(token(subject, email="person@example.com", iss=SITE, aud=SITE, sid=sid))
    assert api.get(ME, headers=h).status_code == 401
    db.execute(
        text(
            """INSERT INTO signin_sessions VALUES (:id,:subject,now(),now()+interval '1 hour','password')"""
        ),
        dict(id=sid, subject=subject),
    )
    db.commit()
    assert api.post(ME + "/age", headers=h, json={"confirmed": True}).is_success
    profile = api.get("/api/v1/people/me", headers=h).json()
    who = profile["id"]
    org = profile["organization"]["id"]
    db.execute(text("UPDATE accounts SET suspended_at=now() WHERE id=:id"), {"id": org})
    db.commit()
    assert api.patch("/api/v1/people/me", headers=h, json={"name": "Other"}).status_code == 403
    db.execute(text("UPDATE accounts SET suspended_at=NULL WHERE id=:id"), {"id": org})
    db.execute(
        text("INSERT INTO signin_policy(account_id,require_two) VALUES (:id,true)"), {"id": org}
    )
    db.commit()
    assert api.get(ME, headers=h).status_code == 403
    db.execute(text("UPDATE signin_sessions SET method='passkey' WHERE sid=:id"), {"id": sid})
    db.commit()
    assert api.get(ME, headers=h).status_code == 200
    db.execute(text("UPDATE people SET deleted_at=now() WHERE id=:id"), {"id": who})
    db.commit()
    assert api.get(ME, headers=h).status_code == 401


@pytest.mark.parametrize("action", ["delete", "email", "password", "disable", "transfer"])
def test_freshness_is_bounded_by_original_login(db: Session, action: str) -> None:
    sid = uuid4().hex
    stmt = text("SELECT signin_fresh(:action,:id)")
    args = {"action": action, "id": sid}
    assert not db.scalar(stmt, args)
    db.execute(
        text(
            """INSERT INTO signin_sessions VALUES (:id,:id,now(),now()+interval '1 day','password')"""
        ),
        args,
    )
    assert db.scalar(stmt, args)
    db.execute(
        text("UPDATE signin_sessions SET login_at=now()-interval '300 seconds' WHERE sid=:id"), args
    )
    assert not db.scalar(stmt, args)


def test_legacy_refresh_cannot_authorize_delete_or_transfer(api: TestClient) -> None:
    h = bearer(token(uuid4().hex, email="alex@example.com"))
    assert api.post(ME + "/age", headers=h, json={"confirmed": True}).is_success
    assert api.delete(ME, headers=h).status_code == 401
    assert (
        api.post(
            "/api/v1/invites", headers=h, json={"role": "owner", "email": "invite@example.com"}
        ).status_code
        == 401
    )
