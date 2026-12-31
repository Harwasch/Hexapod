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
    invalid: list[dict[str, object]] = [
        {"iss": "https://unknown.example.com"},
        {"aud": ORIGIN},
        {"sid": None},
        {"exp": int(time.time()) + 3600},
        {"emailVerified": "true"},
    ]
    for claims in invalid:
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
    db.execute(text("DELETE FROM people"))
    db.commit()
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


def test_two_methods_and_company_policy(api: TestClient, db: Session) -> None:
    subject, sid = uuid4().hex, uuid4().hex
    h = bearer(token(subject, email="user@example.com", iss=SITE, aud=SITE, sid=sid))
    db.execute(
        text(
            "INSERT INTO signin_sessions VALUES (:id,:subject,now(),now()+interval '1 hour','primary')"
        ),
        dict(id=sid, subject=subject),
    )
    db.commit()
    assert api.post(ME + "/age", headers=h, json={"confirmed": True}).is_success
    org = api.get("/api/v1/people/me", headers=h).json()["organization"]["id"]
    db.execute(
        text("""INSERT INTO signin_policy(account_id,require_company,require_two,verified_domain,provider,entitled_plan)
      VALUES (:org,true,true,'example.com','office','default')"""),
        dict(org=org),
    )
    for method, code in [
        ("sso:office", 403),
        ("totp", 403),
        ("totp:sso:other", 403),
        ("totp:sso:office", 200),
        ("backup:sso:office", 200),
        ("passkey", 200),
    ]:
        db.execute(
            text("UPDATE signin_sessions SET method=:m WHERE sid=:sid"), dict(m=method, sid=sid)
        )
        db.commit()
        assert api.get(ME, headers=h).status_code == code
    assert api.get("/api/v1/entitlements", headers=h).json()["sso"] is True
    db.execute(text("UPDATE accounts SET plan='different' WHERE id=:org"), dict(org=org))
    db.commit()
    assert api.get("/api/v1/entitlements", headers=h).json()["sso"] is False


def test_moved_person_has_one_current_address(api: TestClient, db: Session) -> None:
    from app.services.identity import principal_id

    subject, sid = uuid4().hex, uuid4().hex
    old = bearer(token(subject, email="before@example.com"))
    assert api.post(ME + "/age", headers=old, json={"confirmed": True}).is_success
    path = "/api/v1/people/me"
    who = api.get(path, headers=old).json()["id"]
    db.execute(
        text("INSERT INTO signin_links VALUES (:key,:who,:sub,true,false)"),
        dict(key=principal_id(SITE, subject), who=who, sub=subject),
    )
    db.execute(
        text(
            "INSERT INTO signin_sessions VALUES (:sid,:sub,now(),now()+interval '1 day','primary')"
        ),
        dict(sid=sid, sub=subject),
    )
    db.commit()
    hosted = bearer(token(subject, email="after@example.com", iss=SITE, aud=SITE, sid=sid))
    for h in [hosted, old]:
        assert api.get(path, headers=h).json()["id"] == who
    assert (
        db.scalar(text("SELECT email FROM people WHERE id=:who"), dict(who=who))
        == "after@example.com"
    )
    db.execute(
        text("UPDATE signin_links SET revoked=true WHERE person_id=:who AND NOT hosted"),
        dict(who=who),
    )
    db.commit()
    assert api.get(path, headers=old).status_code == 401
    assert api.get(path, headers=hosted).status_code == 200


def test_owner_promotion_needs_recovery(db: Session) -> None:
    from app.services import signin
    from app.services.errors import ConflictError

    org, target = uuid4(), uuid4()
    db.execute(text("INSERT INTO accounts(id,created_at) VALUES(:id,now())"), dict(id=org))
    db.execute(
        text("INSERT INTO signin_policy(account_id,require_two) VALUES (:id,true)"), dict(id=org)
    )
    with pytest.raises(ConflictError):
        signin.check_recovery(db, org, target)


def test_a_new_jwt_cannot_authorize_stale_owner_routes(api: TestClient, db: Session) -> None:
    from app.services import place_keys

    subject, sid = uuid4().hex, uuid4().hex
    db.execute(
        text("""INSERT INTO signin_sessions VALUES (:sid,:sub,now()-interval '6 minutes',
        now()+interval '1 day','passkey')"""),
        dict(sid=sid, sub=subject),
    )
    db.commit()
    address = "member@example.com"
    h = bearer(
        token(subject, email=address, iss=SITE, aud=SITE, sid=sid, auth_time=int(time.time()))
    )
    assert api.post(ME + "/age", headers=h, json={"confirmed": True}).is_success
    profile = api.get("/api/v1/people/me", headers=h).json()
    member = "/api/v1/memberships/" + profile["id"]
    invite_id, code = uuid4(), uuid4().hex + uuid4().hex[:11]
    db.execute(
        text("""INSERT INTO organization_invites(id,account_id,email,role,token_hash,expires_at,invited_by) VALUES
      (:id,:org,:email,'owner',:digest,now()+interval '7 days',:inviter)"""),
        dict(
            id=invite_id,
            inviter=profile["id"],
            org=profile["organization"]["id"],
            email=address,
            digest=place_keys.digest(code),
        ),
    )
    db.commit()
    assert api.delete("/api/v1/organization", headers=h).status_code == 403
    assert (
        api.post(
            "/api/v1/organization/transfer", headers=h, json={"personId": str(uuid4())}
        ).status_code
        == 403
    )
    cases = [
        ("DELETE", ME, None),
        ("PATCH", member, {"role": "viewer"}),
        ("DELETE", member, None),
        ("POST", "/api/v1/organization/leave", None),
        ("POST", "/api/v1/invites", {"role": "owner", "email": "invite@example.com"}),
        ("POST", f"/api/v1/invites/{invite_id}/resend", None),
        ("POST", "/api/v1/invites/accept", {"token": code}),
    ]
    for method, path, payload in cases:
        response = api.request(method, path, headers=h, json=payload)
        assert response.status_code == 401, (method, path, response.status_code)


def test_one_live_authority_read(api: TestClient, db: Session, engine: Engine) -> None:
    from tests.test_query_counts import counting

    sid, sub = uuid4().hex, uuid4().hex
    db.execute(
        text(
            "INSERT INTO signin_sessions VALUES (:sid,:sub,now(),now()+interval '1 day','passkey')"
        ),
        dict(sid=sid, sub=sub),
    )
    db.commit()
    h = bearer(token(sub, email="query@example.com", iss=SITE, aud=SITE, sid=sid))
    assert api.post(ME + "/age", headers=h, json={"confirmed": True}).is_success
    for path, limit in [("/scenes", 7), ("/memberships", 2)]:
        with counting(engine) as statements:
            assert api.get("/api/v1" + path, headers=h).is_success
        assert len(statements) <= limit
        assert (
            sum(
                all(
                    t in sql
                    for t in (
                        "signin_links",
                        "signin_sessions",
                        "people",
                        "memberships",
                        "accounts",
                    )
                )
                for sql in statements
            )
            == 1
        )


def test_directory_revokes_issued_access(api: TestClient, db: Session) -> None:
    from app.services.identity import principal_id

    sid, sub = uuid4().hex, uuid4().hex
    db.execute(
        text(
            "INSERT INTO signin_sessions VALUES (:sid,:sub,now(),now()+interval '1 day','passkey')"
        ),
        dict(sid=sid, sub=sub),
    )
    db.commit()
    h = bearer(token(sub, email="member@example.com", iss=SITE, aud=SITE, sid=sid))
    assert api.post(ME + "/age", headers=h, json={"confirmed": True}).is_success
    who = api.get("/api/v1/people/me", headers=h).json()["id"]
    org, place = uuid4(), uuid4()
    args = dict(
        org=org,
        place=place,
        who=who,
        uid=sub,
        legacy=principal_id(ORIGIN, sub),
        connection=uuid4().hex,
    )
    for stmt in [
        "INSERT INTO accounts(id,created_at,kind) VALUES (:org,now(),'team')",
        "INSERT INTO memberships VALUES(:org,:who,'admin',now())",
        "INSERT INTO signin_links VALUES(:legacy,:who,:uid,false,false)",
        "INSERT INTO signin_policy(account_id,directory,entitled_plan) VALUES(:org,:connection,'default')",
        """INSERT INTO scenes(id,name,created_at,version,phone_owned,keep_improving,owner_id)
        VALUES(:place,'Sample',now(),0,false,false,:org)""",
        """INSERT INTO place_keys(id,owner_id,scene_id,issued_by,key_hash,label,scopes,created_at,expires_at)
            VALUES(gen_random_uuid(),:org,:place,:who,repeat('a',64),'demo',ARRAY['place:view'],
            now(),now()+interval '1 day')""",
        """INSERT INTO organization_invites VALUES(
            gen_random_uuid(),:org,'other@example.com','viewer',:who,repeat('a',64),now()+interval '1 day')""",
        "SELECT signin_remove(:connection,:uid)",
    ]:
        db.execute(text(stmt), args)
    assert db.scalar(text("SELECT revoked_at FROM place_keys WHERE issued_by=:who"), args)
    assert not db.scalar(text("SELECT id FROM organization_invites WHERE invited_by=:who"), args)
    assert db.scalar(text("SELECT revoked FROM signin_links WHERE principal_id=:legacy"), args)
    assert not db.scalar(
        text("SELECT role FROM memberships WHERE account_id=:org AND person_id=:who"), args
    )


def test_hosted_erasure_waits_then_calls_narrow_function(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.config import get_settings
    from app.services.full_delete import finish_accounts

    monkeypatch.setattr(get_settings(), "auth_self_hosted", True)
    args = {"org": uuid4(), "who": uuid4(), "key": uuid4().hex}
    db.execute(text("CREATE SCHEMA auth"))
    db.execute(
        text("""CREATE FUNCTION auth.erase_user(person uuid) RETURNS int LANGUAGE sql AS $$
      UPDATE public.signin_links SET revoked=true WHERE person_id=person RETURNING 1 $$""")
    )
    db.execute(
        text(
            "INSERT INTO accounts(id,principal_id,created_at,deleted_at) VALUES(:org,:key,now(),now())"
        ),
        args,
    )
    db.execute(
        text(
            "INSERT INTO people(id,principal_id,created_at,deleted_at) VALUES(:who,:key,now(),now())"
        ),
        args,
    )
    db.execute(text("INSERT INTO signin_links VALUES(:key,:who,'local',true,false)"), args)
    assert finish_accounts(db) == 0
    for table in ["people", "accounts"]:
        db.execute(
            text(f"UPDATE {table} SET deleted_at=now()-interval '8 days' WHERE principal_id=:key"),
            args,
        )
    assert finish_accounts(db) == 1
    assert db.scalar(text("SELECT revoked FROM signin_links WHERE person_id=:who"), args)
