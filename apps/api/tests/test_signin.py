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
from tests.rlson import read_scope_cost
from tests.test_scan_lockdown import KEY, ORIGIN, _Jwks, bearer, token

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
    assert api.get(ME, headers=h).status_code == 200
    blocked = api.get("/api/v1/entitlements", headers=h)
    assert blocked.status_code == 403
    assert blocked.json()["code"] == "two_step_required"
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
    api.app.state.settings.auth_self_hosted = False  # type: ignore[attr-defined]
    assert api.post(ME + "/age", headers=h, json={"confirmed": True}).is_success
    api.app.state.settings.auth_self_hosted = True  # type: ignore[attr-defined]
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
        assert api.get(ME, headers=h).status_code == 200
        assert api.get("/api/v1/entitlements", headers=h).status_code == code
    assert api.get("/api/v1/entitlements", headers=h).json()["sso"] is True
    db.execute(text("UPDATE accounts SET plan='different' WHERE id=:org"), dict(org=org))
    db.commit()
    assert api.get("/api/v1/entitlements", headers=h).json()["sso"] is False
    db.execute(text("UPDATE accounts SET plan='default' WHERE id=:org"), dict(org=org))
    db.execute(
        text("UPDATE signin_policy SET require_company=false WHERE account_id=:org"), dict(org=org)
    )
    for domain, provider in [(None, "office"), ("example.com", None)]:
        db.execute(
            text("UPDATE signin_policy SET provider=:p,verified_domain=:d WHERE account_id=:org"),
            dict(org=org, p=provider, d=domain),
        )
        db.commit()
        assert api.get("/api/v1/entitlements", headers=h).json()["sso"] is False
    other = uuid4()
    db.execute(text("INSERT INTO accounts(id,created_at) VALUES (:id,now())"), dict(id=other))
    db.execute(
        text("""INSERT INTO signin_policy(account_id,verified_domain,provider,entitled_plan)
                       VALUES(:id,'example.com','office','default')"""),
        dict(id=other),
    )
    db.commit()
    assert api.get("/api/v1/entitlements", headers=h).json()["sso"] is False


def test_moved_person_has_one_current_address(api: TestClient, db: Session) -> None:
    from app.services.identity import principal_id

    subject, sid = uuid4().hex, uuid4().hex
    old = bearer(token(subject, email="before@example.com"))
    api.app.state.settings.auth_self_hosted = False  # type: ignore[attr-defined]
    assert api.post(ME + "/age", headers=old, json={"confirmed": True}).is_success
    api.app.state.settings.auth_self_hosted = True  # type: ignore[attr-defined]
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
        assert len(statements) <= limit + read_scope_cost(statements)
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
    assert not db.scalar(text("SELECT revoked FROM signin_links WHERE principal_id=:legacy"), args)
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


def test_erasure_clears_sign_in_after_going_back(db: Session) -> None:
    from app.config import get_settings
    from app.services.full_delete import finish_accounts

    assert not get_settings().auth_self_hosted
    people = [{"org": uuid4(), "who": uuid4(), "key": uuid4().hex} for _ in range(2)]
    for args, hosted in zip(people, [True, False], strict=True):
        for stmt in [
            "INSERT INTO accounts(id,principal_id,created_at,deleted_at) VALUES(:org,:key,now(),now())",
            "INSERT INTO people(id,principal_id,created_at) VALUES(:who,:key,now())",
            "INSERT INTO signin_links VALUES(:key,:who,'local',:hosted,false)",
        ]:
            db.execute(text(stmt), args | {"hosted": hosted})
    left = "SELECT count(*) FROM people WHERE id=ANY(:ids)"
    ids = {"ids": [args["who"] for args in people]}
    # Without the sign-in tables nothing changes: accounts end as they do today.
    with db.begin_nested() as undo:
        assert finish_accounts(db) == 2
        undo.rollback()
    db.execute(text("CREATE SCHEMA auth"))
    db.execute(text("CREATE TABLE auth.erased(person uuid,deleted_at timestamptz)"))
    db.execute(
        text("""CREATE FUNCTION auth.erase_user(person uuid) RETURNS int LANGUAGE sql AS $$
      INSERT INTO auth.erased SELECT id,deleted_at FROM public.people WHERE id=person RETURNING 1 $$""")
    )
    # Whoever never moved goes at once, the other is held for the seven days.
    assert finish_accounts(db) == 1
    assert db.scalar(text(left), ids) == 1
    assert not db.scalar(text("SELECT count(*) FROM auth.erased"))
    db.execute(
        text("UPDATE accounts SET deleted_at=now()-interval '8 days' WHERE id=:org"), people[0]
    )
    assert finish_accounts(db) == 1
    assert db.scalar(text(left), ids) == 0
    assert db.scalar(
        text("SELECT deleted_at<=now()-interval '7 days' FROM auth.erased WHERE person=:who"),
        people[0],
    )


def test_erasure_ignores_a_schema_the_app_may_not_use(db: Session) -> None:
    """Some other tool may own a schema named auth. Switched off, deletion goes on as today."""
    from app.config import get_settings
    from app.services.full_delete import finish_accounts

    assert not get_settings().auth_self_hosted
    args = {"org": uuid4(), "who": uuid4(), "key": uuid4().hex}
    for stmt in [
        "INSERT INTO accounts(id,principal_id,created_at,deleted_at) VALUES(:org,:key,now(),now())",
        "INSERT INTO people(id,principal_id,created_at) VALUES(:who,:key,now())",
        "INSERT INTO signin_links VALUES(:key,:who,'local',true,false)",
    ]:
        db.execute(text(stmt), args)
    role = "purge_" + uuid4().hex
    erase = "CREATE FUNCTION auth.erase_user(person uuid) RETURNS int LANGUAGE sql AS 'SELECT 1'"
    for schema in [
        ["CREATE SCHEMA auth"],
        ["CREATE SCHEMA auth", erase],
        ["CREATE SCHEMA auth", f"GRANT USAGE ON SCHEMA auth TO {role}"],
        [
            "CREATE SCHEMA auth",
            erase,
            f"GRANT USAGE ON SCHEMA auth TO {role}",
            "REVOKE ALL ON FUNCTION auth.erase_user(uuid) FROM PUBLIC",
        ],
    ]:
        with db.begin_nested() as undo:
            for stmt in [
                f"CREATE ROLE {role}",
                f"GRANT USAGE ON SCHEMA public TO {role}",
                f"GRANT ALL ON ALL TABLES IN SCHEMA public TO {role}",
                f"GRANT ALL ON ALL SEQUENCES IN SCHEMA public TO {role}",
                *schema,
                f"SET LOCAL ROLE {role}",
            ]:
                db.execute(text(stmt))
            assert finish_accounts(db) == 1, schema
            undo.rollback()


def test_trust_configuration_and_claim_types(monkeypatch: pytest.MonkeyPatch) -> None:
    from pydantic import ValidationError

    for field in ("issuer", "jwks"):
        for url in [
            "http://example.com",
            "https://name@example.com",
            "https://:fixture@example.com",
            "https://",
            "https://example.com/#x",
            "https://example.com/?x",
        ]:
            with pytest.raises(ValidationError):
                AuthIssuer.model_validate(HOST | {field: url})
    monkeypatch.setattr(customer_auth, "_jwks", lambda url: _Jwks())
    good = token("active", email="active@example.com", iss=SITE, aud=SITE, sid="valid")
    for key, value in [
        ("organizations", False),
        ("auth_issuers", [AuthIssuer.model_validate(OLD)]),
        (
            "auth_issuers",
            [AuthIssuer.model_validate(HOST), AuthIssuer.model_validate(OLD | {"issuer": SITE})],
        ),
        (
            "auth_issuers",
            [AuthIssuer.model_validate(HOST), AuthIssuer.model_validate(OLD | {"hosted": True})],
        ),
    ]:
        with pytest.raises(UnauthorizedError):
            customer_auth.claims_of(good, config().model_copy(update={key: value}))
    now = int(time.time())
    defaults: dict[str, object] = dict(iss=SITE, aud=SITE, sid="valid")
    for field, bad in [
        ("sid", ""),
        ("sid", 1),
        ("exp", float(now + 500)),
        ("iat", float(now)),
        ("exp", now),
        ("emailVerified", "false"),
    ]:
        with pytest.raises(UnauthorizedError):
            customer_auth.claims_of(
                token("active", email="active@example.com", **(defaults | {str(field): bad})),
                config(),
            )
    with pytest.raises(UnauthorizedError):
        customer_auth.claims_of(
            token("active", iss=SITE, aud=SITE, sid="a", emailVerified=True), config()
        )
    assert "sid" not in customer_auth.claims_of(token("legacy", sid="x"), config())


def test_session_and_link_must_identify_the_same_person(api: TestClient, db: Session) -> None:
    from app.services.identity import principal_id

    sid, sub = uuid4().hex, uuid4().hex
    h = bearer(token(sub, email="current@example.com", iss=SITE, aud=SITE, sid=sid))
    args = {"sid": sid, "sub": sub, "principal": principal_id(SITE, sub)}
    db.execute(
        text(
            "INSERT INTO signin_sessions VALUES (:sid,:sub,now(),now()+interval '1 day','primary')"
        ),
        args,
    )
    db.commit()
    assert api.post(ME + "/age", headers=h, json={"confirmed": True}).is_success
    assert db.scalar(text("SELECT person_id FROM signin_links WHERE principal_id=:principal"), args)
    for column, value in [
        ("revoked", "true"),
        ("subject", "'other'"),
        ("hosted", "false"),
        ("person_id", "gen_random_uuid()"),
    ]:
        db.execute(
            text(
                f"UPDATE signin_links SET {column}={value} WHERE principal_id=:principal RETURNING person_id"
            ),
            args,
        )
        # Use the original person when restoring the binding.
        db.commit()
        assert api.get(ME, headers=h).status_code == 401, column
        db.execute(
            text("""UPDATE signin_links SET revoked=false,subject=:sub,hosted=true,
             person_id=(SELECT id FROM people WHERE principal_id=:principal) WHERE principal_id=:principal"""),
            args,
        )
        db.commit()
    for change in ["expires_at=now()", "subject='someone'", "sid='different'"]:
        db.execute(text(f"UPDATE signin_sessions SET {change} WHERE sid=:sid"), args)
        db.commit()
        assert api.get(ME, headers=h).status_code == 401, change
        db.execute(
            text(
                "UPDATE signin_sessions SET expires_at=now()+interval '1 day',subject=:sub,sid=:sid "
                "WHERE sid IN (:sid,'different')"
            ),
            args,
        )
        db.commit()


def test_personal_delete_ends_hosted_sessions(api: TestClient, db: Session) -> None:
    sid, sub = uuid4().hex, uuid4().hex
    h = bearer(token(sub, email="delete@example.com", iss=SITE, aud=SITE, sid=sid))
    db.execute(
        text(
            "INSERT INTO signin_sessions VALUES (:sid,:sub,now(),now()+interval '1 day','primary')"
        ),
        dict(sid=sid, sub=sub),
    )
    db.execute(text("CREATE SCHEMA auth"))
    db.execute(
        text("""CREATE FUNCTION auth.end_sessions(person uuid) RETURNS int LANGUAGE sql AS $$
       DELETE FROM public.signin_sessions WHERE subject IN
       (SELECT subject FROM public.signin_links WHERE person_id=person) RETURNING 1 $$""")
    )
    db.commit()
    try:
        assert api.post(ME + "/age", headers=h, json={"confirmed": True}).is_success
        org = api.get("/api/v1/people/me", headers=h).json()["organization"]["id"]
        db.execute(
            text("INSERT INTO signin_policy(account_id,require_two) VALUES(:org,true)"),
            dict(org=org),
        )
        db.commit()
        assert api.get("/api/v1/scenes", headers=h).json()["code"] == "two_step_required"
        assert api.delete(ME, headers=h).status_code == 202
        assert not db.scalar(text("SELECT sid FROM signin_sessions WHERE sid=:sid"), dict(sid=sid))
    finally:
        db.execute(text("DROP FUNCTION auth.end_sessions(uuid)"))
        db.execute(text("DROP SCHEMA auth"))
        db.commit()


def test_team_recovery_and_directory_boundaries(api: TestClient, db: Session) -> None:
    from app.services import place_keys

    def login(name: str) -> tuple[dict[str, str], str, str]:
        sid, sub = uuid4().hex, uuid4().hex
        db.execute(
            text(
                "INSERT INTO signin_sessions VALUES (:sid,:sub,now(),now()+interval '1 day','passkey')"
            ),
            dict(sid=sid, sub=sub),
        )
        db.commit()
        h = bearer(token(sub, email=name + "@example.com", iss=SITE, aud=SITE, sid=sid))
        assert api.post(ME + "/age", headers=h, json={"confirmed": True}).is_success
        return h, api.get("/api/v1/people/me", headers=h).json()["id"], sub

    a, who, _ = login("one")
    b, other, uid = login("two")
    org = api.post("/api/v1/organizations", headers=a, json={"name": "Sample"}).json()["id"]
    a["X-Organization"] = org
    secret = uuid4().hex + uuid4().hex[:11]
    args = dict(org=org, person=other, who=who, digest=place_keys.digest(secret))
    db.execute(text("INSERT INTO signin_policy(account_id,require_two) VALUES(:org,true)"), args)
    db.execute(
        text("""INSERT INTO organization_invites VALUES(gen_random_uuid(),:org,
      'two@example.com','owner',:who,:digest,now()+interval '1 day')"""),
        args,
    )
    db.commit()

    def accept() -> int:
        return api.post("/api/v1/invites/accept", headers=b, json={"token": secret}).status_code

    assert accept() == 409
    db.execute(text("UPDATE organization_invites SET role='admin' WHERE token_hash=:digest"), args)
    db.execute(text("INSERT INTO signin_removed VALUES(:org,:person)"), args)
    db.commit()
    assert accept() == 404
    db.execute(text("DELETE FROM signin_removed WHERE account_id=:org"), args)
    db.commit()
    assert accept() == 200
    assert (
        api.patch("/api/v1/memberships/" + other, headers=a, json={"role": "owner"}).status_code
        == 409
    )

    def transfer() -> int:
        return api.post(
            "/api/v1/organization/transfer", headers=a, json={"personId": other}
        ).status_code

    assert transfer() == 409
    db.execute(text("INSERT INTO signin_recovery VALUES(:sub)"), dict(sub=uid))
    db.commit()
    assert transfer() == 200
    b["X-Organization"] = org
    assert api.delete("/api/v1/organization", headers=b).status_code == 202


def test_a_new_invitation_after_removal_lets_the_person_return(
    api: TestClient, db: Session
) -> None:
    from app.services import place_keys

    def login(name: str) -> tuple[dict[str, str], str]:
        sid, sub = uuid4().hex, uuid4().hex
        db.execute(
            text("""INSERT INTO signin_sessions(sid,subject,login_at,expires_at,method)
            VALUES(:sid,:sub,now(),now()+interval '1 day','primary')"""),
            {"sid": sid, "sub": sub},
        )
        db.commit()
        h = bearer(token(sub, email=name + "@example.com", iss=SITE, aud=SITE, sid=sid))
        assert api.post(ME + "/age", headers=h, json={"confirmed": True}).is_success
        return h, api.get("/api/v1/people/me", headers=h).json()["id"]

    owner, who = login("owner")
    back, person = login("back")
    org = api.post("/api/v1/organizations", headers=owner, json={"name": "Sample"}).json()["id"]
    args = {"org": org, "person": person, "who": who}

    def invited(secret: str, sent: str) -> None:
        db.execute(
            text("""INSERT INTO organization_invites VALUES(gen_random_uuid(),:org,
          'back@example.com','viewer',:who,:digest,now()+interval '7 days'+cast(:sent AS interval))"""),
            {**args, "digest": place_keys.digest(secret), "sent": sent},
        )
        db.commit()

    def accept(secret: str) -> int:
        return api.post("/api/v1/invites/accept", headers=back, json={"token": secret}).status_code

    def marked() -> bool:
        return bool(
            db.scalar(text("SELECT count(*) FROM signin_removed WHERE account_id=:org"), args)
        )

    db.execute(
        text("INSERT INTO signin_removed VALUES(:org,:person,now()-interval '1 hour')"), args
    )
    before, after = uuid4().hex + uuid4().hex[:11], uuid4().hex + uuid4().hex[:11]
    invited(before, "-2 hours")
    assert accept(before) == 404 and marked()
    db.execute(text("DELETE FROM organization_invites"))
    invited(after, "-30 minutes")
    assert accept(after) == 200 and not marked()


def test_shared_place_applies_source_policy(api: TestClient, db: Session, engine: Engine) -> None:
    from tests.test_organization_rules import place
    from tests.test_query_counts import counting

    a = bearer(token(uuid4().hex, email="owner@example.com"))
    b = bearer(token(uuid4().hex, email="other@example.com"))
    api.app.state.settings.auth_self_hosted = False  # type: ignore[attr-defined]
    for h in (a, b):
        assert api.post(ME + "/age", headers=h, json={"confirmed": True}).is_success
    api.app.state.settings.auth_self_hosted = True  # type: ignore[attr-defined]
    org = api.get("/api/v1/people/me", headers=a).json()["organization"]["id"]
    p = place(db, org)
    assert api.post(
        f"/api/v1/places/{p.id}/shares",
        headers=a,
        json={"email": "other@example.com", "role": "viewer"},
    ).is_success
    path = f"/api/v1/scenes/{p.id}"
    assert api.get(path, headers=b).status_code == 200
    with counting(engine) as sql:
        assert api.get(path, headers=b).status_code == 200
    assert len(sql) <= 6 + read_scope_cost(sql)
    assert sum("place_shares" in stmt and "signin_allowed" in stmt for stmt in sql) == 1
    db.execute(
        text("INSERT INTO signin_policy(account_id,require_two) VALUES(:org,true)"), dict(org=org)
    )
    db.commit()
    assert api.get(path, headers=b).status_code == 403
    assert api.get(path, headers=b).json()["code"] == "two_step_required"


def test_first_use_respects_a_competing_identity_binding(db: Session) -> None:
    from app.services import signin

    person, principal = uuid4(), uuid4().hex
    claims: dict[str, object] = {"sub": "subject", "sid": "session"}
    signin.bind(db, principal, person, claims)
    signin.bind(db, principal, person, claims)
    with pytest.raises(UnauthorizedError):
        signin.bind(db, principal, uuid4(), claims)
    for other in [{"sub": "other", "sid": "session"}, {"sub": "subject"}]:
        with pytest.raises(UnauthorizedError):
            signin.bind(db, principal, person, dict(other))
    db.execute(
        text("UPDATE signin_links SET revoked=true WHERE principal_id=:key"), dict(key=principal)
    )
    with pytest.raises(UnauthorizedError):
        signin.bind(db, principal, person, claims)


def test_company_entitlement_needs_both_switches() -> None:
    from app.services.entitlements import limits

    for hosted, sso in [(False, True), (True, False), (False, False)]:
        settings = config(hosted).model_copy(update={"sso": sso})
        assert not limits(settings, company_configured=True).sso


def test_personal_access_and_team_fallback(api: TestClient, db: Session) -> None:
    sid, sub = uuid4().hex, uuid4().hex
    db.execute(
        text(
            "INSERT INTO signin_sessions VALUES (:sid,:sub,now(),now()+interval '1 day','primary')"
        ),
        dict(sid=sid, sub=sub),
    )
    db.commit()
    h = bearer(token(sub, email="one@example.com", iss=SITE, aud=SITE, sid=sid))
    assert api.post(ME + "/age", headers=h, json={"confirmed": True}).is_success
    profile = "/api/v1/people/me"
    person = api.get(profile, headers=h).json()
    team = uuid4()
    args = dict(team=team, who=person["id"])
    for stmt in [
        "INSERT INTO accounts(id,created_at,kind) VALUES (:team,now(),'team')",
        "INSERT INTO memberships VALUES(:team,:who,'viewer',now())",
        "UPDATE people SET last_account_id=:team WHERE id=:who",
        """INSERT INTO signin_policy(account_id,require_company,provider,verified_domain,entitled_plan)
                 VALUES(:team,true,'company','example.com','default')""",
    ]:
        db.execute(text(stmt), args)
    db.commit()
    assert api.get(profile, headers=h).json()["organization"] == person["organization"]
    selected = h | {"X-Organization": str(team)}
    from tests.test_organization_rules import place

    place(db, team)
    assert api.get(ME, headers=selected).json()["places"] == 0
    for path in [ME, profile, "/api/v1/organizations"]:
        assert api.get(path, headers=selected).status_code == 200
    for path in ["/api/v1/entitlements", "/api/v1/scenes"]:
        r = api.get(path, headers=selected)
        assert r.status_code == 403
        assert r.json()["code"] == "company_login_required"
    assert api.post("/api/v1/organization/leave", headers=selected).status_code == 204


def test_phone_overlap(api: TestClient, db: Session) -> None:
    sub = uuid4().hex
    h = bearer(token(sub, email="phone@example.com"))
    assert api.post(ME + "/age", headers=h, json={"confirmed": True}).status_code == 403
    api.app.state.settings.auth_self_hosted = False  # type: ignore[attr-defined]
    assert api.post(ME + "/age", headers=h, json={"confirmed": True}).is_success
    api.app.state.settings.auth_self_hosted = True  # type: ignore[attr-defined]
    assert api.delete(ME, headers=h).json()["code"] == "delete_on_web"
    db.execute(text("CREATE SCHEMA auth"))
    db.execute(
        text(
            "CREATE FUNCTION auth.end_sessions(person uuid) RETURNS int LANGUAGE sql AS $$ SELECT 0 $$"
        )
    )
    db.commit()
    try:
        for age, status in [(301, 401), (1, 202)]:
            signed = bearer(token(sub, email="phone@example.com", auth_time=int(time.time()) - age))
            assert api.delete(ME, headers=signed).status_code == status
    finally:
        db.execute(text("DROP SCHEMA auth CASCADE"))
        db.commit()


def test_key_outage_is_retryable(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    import jwt

    def offline(url: str) -> _Jwks:
        raise jwt.PyJWKClientConnectionError("offline")

    monkeypatch.setattr(customer_auth, "_jwks", offline)
    response = api.get(ME, headers=bearer(token("sample")))
    assert response.status_code == 503
    assert response.headers["retry-after"] == "15"


def test_signing_key_cache_bounds(monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import Mock

    import jwt

    clock = [1]
    calls = []
    first: jwt.PyJWK = Mock(spec=jwt.PyJWK, key_id="one")

    def fetch(refresh: bool = False) -> list[jwt.PyJWK]:
        calls.append(refresh)
        if len(calls) > 1:
            raise jwt.PyJWKClientConnectionError("offline")
        return [first]

    source = customer_auth.SigningKeys(SITE)
    monkeypatch.setattr(customer_auth, "monotonic", lambda: clock[0])
    monkeypatch.setattr(source, "get_signing_keys", fetch)
    assert source.lookup("one") is first
    for kid in ["two", "three"]:
        with pytest.raises(jwt.PyJWKClientError):
            source.lookup(kid)
    assert calls == [True]
    clock[0] += 301
    assert source.lookup("one") is first
    assert len(calls) == 2
    with pytest.raises(jwt.PyJWKClientConnectionError):
        source.lookup("four")
    assert len(calls) == 2
    clock[0] += 300
    with pytest.raises(jwt.PyJWKClientConnectionError):
        source.lookup("one")


def test_an_unusable_key_answer_is_an_outage(monkeypatch: pytest.MonkeyPatch) -> None:
    """Against a real server: whatever goes wrong with a refresh, people with a known key stay
    signed in and everyone else is told to try again, never that their sign-in expired."""
    import json
    import socket
    import struct
    from functools import lru_cache
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    import jwt
    from jwt.algorithms import OKPAlgorithm

    from app.services.errors import KeysUnavailableError

    body = jwt.decode(token("sample"), options={"verify_signature": False})
    signed = jwt.encode(body, KEY, algorithm="EdDSA", headers={"kid": "one"})
    public = json.loads(OKPAlgorithm.to_jwk(KEY.public_key()))
    good = json.dumps({"keys": [{**public, "kid": "one", "alg": "EdDSA"}]}).encode()
    answer: list[tuple[int, bytes] | None] = [(200, good)]

    class Keys(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            reply = answer[0]
            if reply is None:
                # Close with a reset instead of an answer.
                self.connection.setsockopt(
                    socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0)
                )
                self.connection.close()
                return
            self.send_response(reply[0])
            self.end_headers()
            self.wfile.write(reply[1])

        def log_message(self, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Keys)
    Thread(target=server.serve_forever, daemon=True).start()
    settings = config()
    settings.auth_issuers[1].jwks = f"http://127.0.0.1:{server.server_port}/keys"
    clock = [1000.0]
    monkeypatch.setattr(customer_auth, "monotonic", lambda: clock[0])
    monkeypatch.setattr(customer_auth, "_jwks", lru_cache(customer_auth.SigningKeys))
    try:
        for broken in [
            (200, b"<html>down</html>"),
            (200, b"{}"),
            (200, b"[]"),
            (200, b'{"keys":[]}'),
            (200, b'{"keys":[{"kid":"x","kty":"unknown"}]}'),
            (503, b""),
            None,
        ]:
            customer_auth._jwks.cache_clear()
            answer[0] = (200, good)
            assert customer_auth.claims_of(signed, settings)["sub"] == "sample"
            answer[0] = broken
            clock[0] += 301
            for _ in range(2):
                assert customer_auth.claims_of(signed, settings)["sub"] == "sample", broken
            clock[0] += 300
            with pytest.raises(KeysUnavailableError):
                customer_auth.claims_of(signed, settings)
            customer_auth._jwks.cache_clear()
            with pytest.raises(KeysUnavailableError):
                customer_auth.claims_of(signed, settings)
    finally:
        server.shutdown()
        server.server_close()


def test_keys_that_ran_out_are_fetched_once_for_everyone(monkeypatch: pytest.MonkeyPatch) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from unittest.mock import Mock

    import jwt

    clock, calls, down = [0.0], [0], [False]
    key = Mock(key_id="one")

    def fetch(refresh: bool = False) -> list[Mock]:
        calls[0] += 1
        time.sleep(0.2)
        if down[0]:
            raise jwt.PyJWKClientConnectionError("down")
        return [key]

    source = customer_auth.SigningKeys(SITE)
    monkeypatch.setattr(customer_auth, "monotonic", lambda: clock[0])
    monkeypatch.setattr(source, "get_signing_keys", fetch)
    assert source.lookup("one") is key

    def ask(start: Barrier) -> object:
        start.wait()
        try:
            return source.lookup("one")
        except jwt.PyJWKClientConnectionError:
            return "again"

    with ThreadPoolExecutor(6) as pool:
        for quiet, answer in [(601.0, key), (1300.0, key), (2000.0, "again")]:
            clock[0], calls[0], down[0] = quiet, 0, answer == "again"
            start = Barrier(6)
            assert list(pool.map(ask, [start] * 6)) == [answer] * 6
            assert calls[0] == 1


def test_one_slow_refresh_holds_up_nobody_with_a_known_key(monkeypatch: pytest.MonkeyPatch) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from unittest.mock import Mock

    import jwt

    clock = [1.0]
    started, finish, calls = Event(), Event(), []
    first, second = (Mock(spec=jwt.PyJWK, key_id=kid) for kid in ("one", "two"))

    def fetch(refresh: bool = False) -> list[jwt.PyJWK]:
        calls.append(refresh)
        started.set()
        assert finish.wait(10)
        return [first] if len(calls) == 1 else [first, second]

    source = customer_auth.SigningKeys(SITE)
    monkeypatch.setattr(customer_auth, "monotonic", lambda: clock[0])
    monkeypatch.setattr(source, "get_signing_keys", fetch)
    with ThreadPoolExecutor(4) as pool:
        # Nothing is known yet: everyone waits for the one fetch.
        cold = [pool.submit(source.lookup, "one") for _ in range(3)]
        assert started.wait(5)
        assert not any(future.done() for future in cold)
        finish.set()
        assert all(future.result(5) is first for future in cold)
        assert calls == [True]
        # A stranger's unknown key id starts a slow refresh.
        started.clear()
        finish.clear()
        clock[0] += 16
        stranger = pool.submit(source.lookup, "two")
        assert started.wait(5)
        clock[0] += 16
        known = pool.submit(source.lookup, "one")
        try:
            assert known.result(2) is first
            # A new key may be on its way, so this is not yet a refusal.
            with pytest.raises(jwt.PyJWKClientConnectionError):
                pool.submit(source.lookup, "three").result(2)
        finally:
            finish.set()
        assert stranger.result(5) is second
        assert calls == [True, True]
        with pytest.raises(jwt.PyJWKClientError, match="Unknown"):
            source.lookup("three")


def test_directory_departure_leaves_a_personal_home(api: TestClient, db: Session) -> None:
    sid, sub, directory = uuid4().hex, uuid4().hex, uuid4().hex
    db.execute(
        text(
            "INSERT INTO signin_sessions VALUES (:sid,:sub,now(),now()+interval '1 day','primary')"
        ),
        dict(sid=sid, sub=sub),
    )
    db.commit()
    h = bearer(token(sub, email="leaving@example.com", iss=SITE, aud=SITE, sid=sid))
    assert api.post(ME + "/age", headers=h, json={"confirmed": True}).is_success
    profile = "/api/v1/people/me"
    before = api.get(profile, headers=h).json()
    org = before["organization"]["id"]
    args = dict(sub=sub, org=org, who=before["id"], directory=directory)
    db.execute(
        text("INSERT INTO signin_policy(account_id,directory) VALUES(:org,:directory)"), args
    )
    db.execute(text("UPDATE accounts SET suspended_at=now() WHERE id=:org"), args)
    db.execute(text("SELECT signin_remove(:directory,:sub)"), args)
    db.commit()
    assert db.scalar(
        text("SELECT owner_required FROM accounts WHERE id=:org AND kind='team'"), args
    )
    assert (
        db.scalar(
            text(
                """SELECT count(*) FROM memberships m JOIN people p ON m.person_id=p.id JOIN accounts
            a ON a.id=m.account_id WHERE p.id=:who AND a.id=p.legacy_account_id AND
            a.principal_id=p.principal_id AND a.kind='personal' AND m.role='owner'"""
            ),
            args,
        )
        == 1
    )
    assert api.get(profile, headers=h | {"X-Organization": org}).status_code == 404
    after = api.get(profile, headers=h).json()
    assert after["id"] == before["id"] and after["organization"]["id"] != org


def test_pending_person_hold(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import get_settings
    from app.services.full_delete import finish_accounts

    monkeypatch.setattr(get_settings(), "auth_self_hosted", True)
    db.execute(
        text(
            "INSERT INTO accounts(id,principal_id,created_at,deleted_at) VALUES(gen_random_uuid(),:key,now(),now())"
        ),
        dict(key=uuid4().hex),
    )
    assert finish_accounts(db) == 0


def test_login_clock_never_sends_a_hosted_claim(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.signin import fresh

    calls = []

    def record(_stmt: object, args: dict[str, object]) -> bool:
        calls.append(args)
        return True

    monkeypatch.setattr(db, "scalar", record)
    for sid in ["session", ""]:
        fresh(db, sid, "delete", legacy_time=123)
    assert calls == [
        {"action": "delete", "sid": "session", "stamp": None},
        {"action": "delete", "sid": None, "stamp": 123},
    ]


def test_unresolved_link_stops_before_provisioning(
    api: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services import organizations
    from app.services.identity import principal_id

    sid, sub = uuid4().hex, uuid4().hex
    h = bearer(token(sub, email="alias@example.com", iss=SITE, aud=SITE, sid=sid))
    args = dict(sid=sid, sub=sub, key=principal_id(SITE, sub))
    db.execute(
        text("INSERT INTO signin_links VALUES(:key,gen_random_uuid(),:sub,true,false)"), args
    )
    db.execute(
        text(
            "INSERT INTO signin_sessions VALUES(:sid,:sub,now(),now()+interval '1 day','primary')"
        ),
        args,
    )
    db.commit()
    attempts = []
    monkeypatch.setattr(organizations, "reconcile", lambda *args: attempts.append(True))
    assert api.get(ME, headers=h).status_code == 401
    assert not attempts
