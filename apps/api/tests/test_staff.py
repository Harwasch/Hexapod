"""Staff calls use real signed sessions and independent request transactions."""

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, select, text
from sqlalchemy.orm import Session

from app.api.deps import _db
from app.main import create_app
from app.models.account import AuditEvent, Person
from app.models.base import utcnow
from app.models.signin import SigninSession
from app.services import customer_auth
from tests.test_organizations import sent as sent
from tests.test_scan_lockdown import _Jwks, bearer, token
from tests.test_signin import SITE, config

V = "/api/v1"
S = V + "/staff/"
Headers = dict[str, str]
WHY = {"reason": "recovery"}


@pytest.fixture
def api(engine: Engine, db: Session, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    db.execute(delete(Person))
    db.commit()
    settings = config()
    settings.staff_login = True
    settings.api_service_keys = "live=" + uuid4().hex + uuid4().hex
    app = create_app(settings)
    monkeypatch.setattr(customer_auth, "_jwks", lambda url: _Jwks())

    def session() -> Iterator[Session]:
        with Session(engine, expire_on_commit=False) as made:
            yield made

    app.dependency_overrides[_db] = session
    with TestClient(app) as client:
        yield client


def person(
    api: TestClient, db: Session, role: str = "", method: str = "totp"
) -> tuple[Headers, UUID, UUID]:
    sid, sub = uuid4().hex, uuid4().hex
    db.add(
        SigninSession(
            sid=sid,
            subject=sub,
            method=method,
            login_at=utcnow(),
            expires_at=utcnow() + timedelta(hours=1),
        )
    )
    db.commit()
    h = bearer(token(sub, email=sub + "@example.com", iss=SITE, aud=SITE, sid=sid))
    assert api.post(V + "/me/age", headers=h, json={"confirmed": True}).is_success
    profile = api.get(V + "/people/me", headers=h).json()
    who = UUID(profile["id"])
    if role:
        db.execute(
            text("INSERT INTO staff(person_id, role) VALUES (:id,:role)"), dict(id=who, role=role)
        )
        db.commit()
    return h, who, UUID(profile["organization"]["id"])


def machine(api: TestClient) -> Headers:
    return bearer(api.app.state.settings.api_write_token)  # type: ignore[attr-defined]


def events(db: Session, who: UUID) -> list[AuditEvent]:
    return list(
        db.scalars(
            select(AuditEvent)
            .where(AuditEvent.actor_id == who, AuditEvent.actor_kind == "staff")
            .order_by(AuditEvent.id)
        )
    )


def test_off() -> None:
    settings = config()
    assert type(settings).model_fields["staff_login"].default is False
    assert not settings.staff_login
    assert not any(path.startswith(S) for path in create_app(settings).openapi()["paths"])
    settings.staff_login = True
    settings.api_service_keys = "live=" + uuid4().hex + uuid4().hex
    assert S + "session" in create_app(settings).openapi()["paths"]


def test_proof(api: TestClient, db: Session) -> None:
    h, who, _ = person(api, db, "admin", "primary")

    def check(headers: Headers) -> int:
        return api.post(S + "session", headers=headers, json=WHY).status_code

    for invalid in (h, {}, machine(api), person(api, db)[0]):
        assert check(invalid) in (401, 403)
    row = db.scalar(
        select(SigninSession)
        .join_from(SigninSession, Person, Person.email == SigninSession.subject + "@example.com")
        .where(Person.id == who)
    )
    assert row
    for method in ("passkey", "sso:totp", "totp-other", "backup", "totp", "totp:sso:company"):
        row.method = method
        db.commit()
        assert check(h) == (200 if method in ("totp", "backup", "totp:sso:company") else 403)
    assert len(events(db, who)) == 3
    assert check(bearer(token(row.subject, email=row.subject + "@example.com", sid=row.sid))) in (
        401,
        403,
    )
    row.expires_at = utcnow()
    db.commit()
    assert check(h) == 401


def test_bootstrap(api: TestClient, db: Session) -> None:
    from app.services.errors import ConflictError
    from app.services.staff import bootstrap

    settings = config()
    _, who, _ = person(api, db)
    with pytest.raises(ConflictError):
        bootstrap(db, settings, who)
    settings.staff_login = True
    for switch in ("organizations", "auth_self_hosted"):
        setattr(settings, switch, False)
        with pytest.raises(ConflictError):
            bootstrap(db, settings, who)
        setattr(settings, switch, True)
    bootstrap(db, settings, who)
    db.commit()
    assert db.scalar(text("SELECT role FROM staff WHERE person_id=:id"), dict(id=who)) == "admin"
    assert events(db, who)[0].detail == {"reason": "bootstrap"}
    with pytest.raises(ConflictError):
        bootstrap(db, settings, who)


def test_role_race(api: TestClient, db: Session) -> None:
    a, x, _ = person(api, db, "admin")
    b, y, _ = person(api, db, "admin")
    c, z, _ = person(api, db, "support")

    def change(headers: Headers, target: UUID, role: str | None = None) -> int:
        return api.post(
            S + "role", headers=headers, json={**WHY, "personId": str(target), "role": role}
        ).status_code

    assert change(c, z, "admin") == 403
    assert change(a, z, "superuser") == 422
    assert change(a, x) == 409
    assert api.delete(V + "/me", headers=a).status_code == 409
    assert change(a, z, "operator") == 200
    assert change(a, z) == 200
    assert api.post(S + "session", headers=c, json=WHY).status_code == 403
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(change, [a, b], [y, x]))
    assert sorted(results) == [200, 403]
    assert db.scalar(text("SELECT count(*) FROM staff WHERE role='admin'")) == 1
    assert sum(e.action == "staff.role" for w in (x, y) for e in events(db, w)) == 3


def test_machine_boundary(api: TestClient, db: Session) -> None:
    h, _, org = person(api, db, "admin")
    from app.models.scene import Scene

    scene = Scene(owner_id=org, name="Field")
    db.add(scene)
    db.commit()
    operator = machine(api)
    path = V + f"/scenes/{scene.id}"
    place = V + f"/places/{scene.id}/support"
    assert api.post(place, headers=h, json={"reason": "help", "hours": 24}).is_success
    for prefix in (V, "/v1"):
        assert api.get(prefix + f"/scenes/{scene.id}", headers=operator).status_code == 404
        assert str(scene.id) not in api.get(prefix + "/scenes", headers=operator).text
    assert api.get(V + "/scenes", headers=operator).is_success
    for key in ("Origin", "Sec-Fetch-Mode"):
        assert api.get(V + "/scenes", headers=operator | {key: "cors"}).status_code == 403
    assert (
        api.post(
            V + "/me/founder", headers=h, json={"operatorToken": operator["Authorization"][7:]}
        ).status_code
        == 403
    )
    api.app.state.settings.staff_login = False  # type: ignore[attr-defined]
    assert api.get(path, headers=operator).is_success
    assert str(scene.id) in api.get(V + "/scenes", headers=operator | {"Origin": SITE}).text


@pytest.mark.parametrize("role", ["support", "operator", "admin", ""])
def test_staff_permissions(api: TestClient, db: Session, role: str) -> None:
    from app.services.staff import allowed
    from tests.test_scan_lockdown import routes

    expected = {"session", "find", "customer", "visit", "reports", "requests", "resend"}
    ops = expected | {"suspend", "restore"}
    admin = ops | {"credit", "refund", "role", "directory", "assign", "retire"}
    published = {(m, p) for m, p, _ in routes(api) if p.startswith(S)}
    assert len(published) == 15
    assert published == {("POST", S + action) for action in admin}
    actions = {"support": expected, "operator": ops, "admin": admin, "": set()}[role]
    from app.models.account import PlaceShare
    from app.models.scene import Scene

    h, actor, own = person(api, db, role)
    _, _, other = person(api, db)
    places = [Scene(owner_id=org, name="Sample") for org in (own, other, other)]
    db.add_all(places)
    db.flush()
    db.add(
        PlaceShare(
            scene_id=places[2].id,
            account_id=other,
            person_id=actor,
            email=db.get_one(Person, actor).email,
            role="editor",
        )
    )
    db.commit()
    assert not allowed(role, "unknown")
    for action in admin:
        assert allowed(role, action) == (action in actions)
        response = api.post(S + action, headers=h, json={})
        assert response.status_code == (422 if action in actions else 403)
        for place in places:
            ids = dict(organizationId=str(place.owner_id), placeId=str(place.id))
            assert api.post(S + action, headers=h, json=ids).status_code == response.status_code
    for place in places:
        ids = dict(organizationId=str(place.owner_id), placeId=str(place.id))
        assert api.post(S + "visit", headers=h, json=ids | WHY).status_code == (
            404 if role else 403
        )
    if role:
        data = api.post(S + "session", headers=h, json=WHY).json()
        assert data["role"] == role and set(data["actions"]) == actions
    assert not allowed("new-role", "session")


def test_last_admin(db: Session, api: TestClient) -> None:
    from app.services.errors import ConflictError
    from app.services.staff import change_role

    _, admin, _ = person(api, db, "admin")
    with pytest.raises(ConflictError):
        change_role(db, uuid4(), admin, "operator")


@pytest.mark.parametrize("role", ["support", "operator", "admin"])
def test_visits(api: TestClient, db: Session, role: str) -> None:
    from app.models.account import AccessLog, SupportGrant
    from app.models.scene import Scene

    customer, _, org = person(api, db)
    peer, _, other = person(api, db)
    scene = Scene(owner_id=org, name="Field")
    another = Scene(owner_id=org, name="Shed")
    db.add_all([scene, another])
    db.commit()
    data = dict(**WHY, organizationId=str(org), placeId=str(scene.id))
    path = V + f"/places/{scene.id}/support"
    h, actor, _ = person(api, db, role)

    def visit(**overrides: str) -> int:
        r = api.post(S + "visit", headers=h, json=data | overrides)
        if r.is_success:
            assert r.json()["scene"]["name"] == "Field"
            assert "no-store" in r.headers["cache-control"]
        return r.status_code

    assert visit() == 404
    grant = UUID(
        api.post(path, headers=customer, json={"reason": "help", "hours": 24}).json()["id"]
    )
    assert visit(organizationId=str(other)) == 404
    assert visit(placeId=str(another.id)) == 404
    assert visit(reason="") == 422
    assert visit() == 200
    assert events(db, actor)[0].detail == WHY
    row = db.get_one(SupportGrant, grant)
    row.expires_at = utcnow()
    db.commit()
    assert visit() == 404
    row.expires_at = utcnow() + timedelta(hours=1)
    db.commit()
    assert api.delete(path + "/" + str(grant), headers=customer).is_success
    assert visit() == 404
    activity = V + "/activity?action=support.visit"
    assert len(api.get(activity, headers=customer).json()) == 1
    assert not api.get(activity, headers=peer).json()
    assert len(list(db.scalars(select(AccessLog).where(AccessLog.scene_id == scene.id)))) == 1


def test_suspend(api: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.models.account import Account
    from app.models.scene import Scene
    from app.services import audit

    h, actor, _ = person(api, db, "operator")
    member, _, org = person(api, db)
    scene = Scene(name="Field", owner_id=org)
    db.add(scene)
    db.commit()
    path = V + f"/places/{scene.id}"
    key = bearer(
        api.post(
            path + "/keys", headers=member, json={"label": "test", "scopes": ["place:read"]}
        ).json()["key"]
    )
    secret = api.post(path + "/links", headers=member, json={"days": 7}).json()["token"]
    link = bearer(api.post(V + "/shares/open", json={"token": secret}).json()["bearer"])
    read = V + f"/scenes/{scene.id}"
    value = {**WHY, "organizationId": str(org)}

    def change(action: str) -> int:
        return api.post(S + action, headers=h, json=value).status_code

    def fail(*args: object, **kwargs: object) -> None:
        raise RuntimeError("activity unavailable")

    with monkeypatch.context() as m:
        m.setattr(audit, "record", fail)
        with pytest.raises(RuntimeError, match="activity unavailable"):
            change("suspend")
    assert not db.get_one(Account, org).suspended_at
    for state, code in (("suspend", 401), ("restore", 200)):
        assert change(state) == 200
        assert change(state) == 409
        assert api.get(read, headers=member).is_success
        assert api.patch(V + "/people/me", headers=member, json={"name": "New"}).is_success == (
            code == 200
        )
        assert api.get(read, headers=key).status_code == code
        assert api.get(read, headers=link).status_code == code
        assert api.post(V + "/shares/open", json={"token": secret}).is_success == (code == 200)
    assert [(e.action, e.detail) for e in events(db, actor)] == [
        ("staff.suspend", WHY),
        ("staff.restore", WHY),
    ]


def test_customer(api: TestClient, db: Session) -> None:
    from app.models import Capture, Job
    from app.models.account import Account, UsageEvent
    from app.models.enums import CaptureKind
    from app.models.report import Report
    from app.models.scan_request import ScanRequest
    from app.models.scene import Scene

    h, actor, _ = person(api, db, "support")
    _, who, org = person(api, db)
    _, _, other = person(api, db)
    customer = db.get_one(Account, org)
    customer.plan = "trial"
    customer.name = "North"
    email = db.get_one(Person, who).email
    assert email
    for target in (org, other):
        capture = Capture(owner_id=target, name="Sample", slug=uuid4().hex, kind=CaptureKind.VIDEO)
        db.add(capture)
        db.flush()
        db.add_all(
            [
                Job(capture_id=capture.id, recipe="sample", recipe_version="1"),
                UsageEvent(owner_id=target, kind="scan"),
                UsageEvent(owner_id=target, kind="scan", at=utcnow() - timedelta(days=2)),
                Scene(owner_id=target, name="Deleted", deleted_at=utcnow()),
                Scene(owner_id=target, name="Private"),
            ]
        )
    db.add_all(
        [
            Report(email=email, reason="Help"),
            ScanRequest(email=email, name="Visitor", notes="Tree", video_token_hash=uuid4().hex),
        ]
    )
    db.commit()
    for query in (email, "north", str(org)):
        rows = api.post(S + "find", headers=h, json={**WHY, "query": query}).json()
        assert [row["id"] for row in rows] == [str(org)]
    value = {**WHY, "organizationId": str(org)}
    r = api.post(S + "customer", headers=h, json=value)
    info = r.json()
    assert info["plan"] == "trial" and not info["deletedAt"] and not info["suspendedAt"]
    assert [m["email"] for m in info["people"]] == [email]
    assert len(info["builds"]) == info["dailyScans"] == len(info["places"]) == 1
    assert info["generatedBytes"] is None and "Private" not in r.text
    assert api.post(S + "reports", headers=h, json=WHY).json()[0]["reason"] == "Help"
    response = api.post(S + "requests", headers=h, json=WHY)
    assert response.json()[0]["notes"] == "Tree" and "token" not in response.text
    customer.deleted_at = utcnow()
    db.commit()
    assert api.post(S + "customer", headers=h, json=value).json()["deletedAt"]
    assert (
        api.post(S + "visit", headers=h, json={**value, "placeId": info["places"][0]}).status_code
        == 404
    )
    assert [e.action for e in events(db, actor)] == ["staff.find"] * 3 + [
        "staff.customer",
        "staff.reports",
        "staff.requests",
        "staff.customer",
    ]


def test_invitation(api: TestClient, db: Session, sent: list[str]) -> None:
    from app.models.account import Membership, OrganizationInvite

    h, actor, other = person(api, db, "support")
    member, owner, org = person(api, db)
    recipient, who, _ = person(api, db)
    db.add(Membership(account_id=other, person_id=owner, role="admin"))
    db.commit()
    invite = api.post(
        V + "/invites",
        headers=member,
        json={"email": db.get_one(Person, who).email, "role": "editor"},
    ).json()
    value = dict(**WHY, organizationId=str(org), inviteId=invite["id"])
    assert (
        api.post(S + "resend", headers=h, json=value | {"organizationId": str(other)}).status_code
        == 404
    )
    assert api.post(S + "resend", headers=h, json=value).is_success
    assert len(sent) == 2 and sent[0] != sent[1]
    pending = db.get_one(OrganizationInvite, UUID(invite["id"]))
    assert pending.invited_by == owner
    assert timedelta(days=6) < pending.expires_at - utcnow() <= timedelta(days=7)
    for secret, code in zip([*sent, sent[1]], [404, 200, 404], strict=True):
        assert (
            api.post(V + "/invites/accept", headers=recipient, json={"token": secret}).status_code
            == code
        )
    assert api.post(S + "resend", headers=h, json=value).status_code == 404
    assert "staff.resend" in {e.action for e in events(db, actor)}


@pytest.fixture
def end_sessions(db: Session) -> Iterator[None]:
    db.execute(text("CREATE SCHEMA auth"))
    db.execute(
        text("""CREATE FUNCTION auth.end_sessions(person uuid) RETURNS int LANGUAGE sql AS $$
       DELETE FROM public.signin_sessions WHERE subject IN
       (SELECT subject FROM public.signin_links WHERE person_id=person) RETURNING 1 $$""")
    )
    db.commit()
    try:
        yield
    finally:
        db.rollback()
        db.execute(text("DROP FUNCTION auth.end_sessions(uuid)"))
        db.execute(text("DROP SCHEMA auth"))
        db.commit()


@pytest.mark.usefixtures("end_sessions")
def test_recovery(api: TestClient, db: Session) -> None:
    from app.models.account import Account, Membership

    h, actor, _ = person(api, db, "admin")
    _, who, org = person(api, db)
    _, new, other = person(api, db)
    team = Account(name="Team", kind="team")
    db.add(team)
    db.flush()
    db.add_all(
        [
            Membership(account_id=team.id, person_id=who, role="owner"),
            Membership(account_id=team.id, person_id=new, role="admin"),
            Membership(account_id=team.id, person_id=actor, role="viewer"),
        ]
    )
    db.commit()

    def act(action: str, customer: UUID, member: UUID) -> int:
        return api.post(
            S + action,
            headers=h,
            json=dict(**WHY, organizationId=str(customer), personId=str(member)),
        ).status_code

    assert act("assign", team.id, new) == 409
    assert act("retire", other, who) == 404
    assert act("retire", team.id, who) == 404
    assert act("assign", other, who) == 404
    assert act("retire", team.id, actor) == 409
    assert act("retire", org, who) == 409
    reason = {"reason": "customer_request"}
    assert api.post(
        S + "retire", headers=h, json={**reason, "organizationId": str(org), "personId": str(who)}
    ).is_success
    assert not db.scalar(
        text(
            "SELECT sid FROM signin_sessions JOIN signin_links USING(subject) WHERE person_id=:id"
        ),
        {"id": who},
    )
    assert {"staff.retire", "person.deleted"} <= {
        e.action for e in events(db, actor) if e.detail == reason
    }
    db.refresh(team)
    assert team.owner_required
    assert act("assign", team.id, actor) == 409
    assert act("assign", team.id, new) == 200
    db.refresh(team)
    assert not team.owner_required and db.get_one(Membership, (team.id, new)).role == "owner"
    assert {"organization.recovered", "staff.assign"} <= {
        e.action for e in events(db, actor) if e.detail == WHY
    }
    assert api.post(S + "directory", headers=h, json=WHY).json()[0]["id"] == str(actor)
    assert events(db, actor)[-1].action == "staff.directory"


def test_adjustments(api: TestClient, db: Session) -> None:
    from app.models.account import Account

    h, actor, _ = person(api, db, "admin")
    _, _, org = person(api, db)
    calls = []

    class Billing:
        def adjust(
            self,
            db: Session,
            account: Account,
            action: str,
            amount: int,
            reference: UUID,
            staff: UUID,
        ) -> None:
            calls.append((account.id, action, amount, reference, staff))

    state = api.app.state  # type: ignore[attr-defined]
    why = {**WHY, "organizationId": str(org)}
    value = {**why, "amount": 25, "reference": str(uuid4())}
    state.staff_billing = Billing()
    assert api.post(S + "credit", headers=h, json=value).status_code == 409
    state.settings.billing = "test"
    assert api.post(S + "customer", headers=h, json=why).json()["adjustments"] is True
    for bad in ("25", 100_000_000, True):
        assert api.post(S + "credit", headers=h, json=value | {"amount": bad}).status_code == 422
    for action in ("refund", "credit"):
        assert api.post(S + action, headers=h, json=value | {"amount": 0}).status_code == 422
        assert api.post(S + action, headers=h, json=value).is_success
        assert calls[-1] == (org, action, 25, UUID(str(value["reference"])), actor)
        assert api.post(S + action, headers=h, json=value).status_code == 409
    assert len(calls) == 2
    assert [e.action for e in events(db, actor)] == [
        "staff.customer",
        "staff.refund",
        "staff.credit",
    ]
    del state.staff_billing
    assert api.post(S + "refund", headers=h, json=value).status_code == 409


def test_prerequisites() -> None:
    for switch in ("organizations", "auth_self_hosted"):
        settings = config()
        settings.staff_login = True
        setattr(settings, switch, False)
        with pytest.raises(RuntimeError, match="STAFF_LOGIN"):
            create_app(settings)


def test_unknown_route(api: TestClient, db: Session) -> None:
    h, _, _ = person(api, db, "admin")
    for path, method in (("unexpected", "POST"), ("new/customer", "POST"), ("session", "GET")):
        api.app.add_api_route(S + path, lambda: None, methods=[method])  # type: ignore[attr-defined]
        assert api.request(method, S + path, headers=h, json=WHY).status_code == 403


def test_live_checks(api: TestClient, db: Session) -> None:
    from app.models.signin import SigninLink

    h, actor, _ = person(api, db, "admin")
    row = db.scalar(
        select(SigninSession)
        .join(SigninLink, SigninLink.subject == SigninSession.subject)
        .where(SigninLink.person_id == actor)
    )
    assert row
    unverified = bearer(
        token(
            row.subject,
            email="person@example.com",
            iss=SITE,
            aud=SITE,
            sid=row.sid,
            emailVerified=False,
        )
    )
    assert api.post(S + "session", headers=unverified, json=WHY).status_code == 403
    row.login_at = utcnow() - timedelta(minutes=6)
    db.commit()
    _, who, org = person(api, db)
    value = dict(**WHY, organizationId=str(org), personId=str(who))
    for action in ("assign", "retire"):
        assert api.post(S + action, headers=h, json=value).status_code == 403
    target = db.get_one(Person, who)
    target.deleted_at = utcnow()
    db.commit()
    assert (
        api.post(
            S + "role", headers=h, json={**WHY, "role": "admin", "personId": str(who)}
        ).status_code
        == 404
    )
    from app.models.account import Account

    original = db.get_one(Person, actor)
    original.age_confirmed_at = None
    db.get_one(Account, original.legacy_account_id).age_confirmed_at = None
    db.commit()
    assert api.post(S + "session", headers=h, json=WHY).status_code == 403
    assert not events(db, actor)


@pytest.mark.parametrize("revoke", ["role", "session", "read"])
def test_staff_lock(db: Session, api: TestClient, engine: Engine, revoke: str) -> None:
    from threading import Event

    from sqlalchemy import event

    from app.services import staff

    h, actor, _ = person(api, db, "admin")
    _, who, _ = person(api, db)
    requested = Event()

    def watch(conn: object, cursor: object, query: str, *args: object) -> None:
        if "staff" in query and "advisory" in query:
            requested.set()

    staff.serialize(db)
    event.listen(engine, "before_cursor_execute", watch)
    try:
        with ThreadPoolExecutor(1) as pool:
            task = pool.submit(
                api.post,
                S + ("session" if revoke == "read" else "role"),
                headers=h,
                json=WHY if revoke == "read" else {**WHY, "role": "admin", "personId": str(who)},
            )
            try:
                assert requested.wait(5)
                if revoke in {"role", "read"}:
                    db.execute(text("DELETE FROM staff WHERE person_id=:id"), {"id": actor})
                else:
                    db.execute(
                        text(
                            "DELETE FROM signin_sessions WHERE subject IN "
                            "(SELECT subject FROM signin_links WHERE person_id=:id)"
                        ),
                        {"id": actor},
                    )
                db.commit()
            finally:
                db.rollback()
            assert task.result().status_code == 403
    finally:
        event.remove(engine, "before_cursor_execute", watch)


def test_resend_limits(api: TestClient, db: Session, sent: list[str]) -> None:
    from app.models.account import Membership, OrganizationInvite
    from app.models.signin import SigninLink

    h, actor, _ = person(api, db, "support")
    owner, who, org = person(api, db)
    invite = api.post(
        V + "/invites", headers=owner, json={"email": "sample@example.com", "role": "owner"}
    ).json()
    value = dict(**WHY, organizationId=str(org), inviteId=invite["id"])
    row = db.scalar(
        select(SigninSession)
        .join(SigninLink, SigninLink.subject == SigninSession.subject)
        .where(SigninLink.person_id == actor)
    )
    assert row
    row.login_at = utcnow() - timedelta(hours=1)
    db.commit()
    assert api.post(S + "resend", headers=h, json=value).status_code == 403
    row.login_at = utcnow()
    member = db.get_one(Membership, (org, who))
    member.role = "admin"
    db.commit()
    assert api.post(S + "resend", headers=h, json=value).status_code == 404
    db.get_one(OrganizationInvite, UUID(invite["id"])).role = "viewer"
    member.role = "editor"
    db.commit()
    assert api.post(S + "resend", headers=h, json=value).status_code == 404
    member.role = "owner"
    db.commit()
    api.app.state.settings.invite_address_per_day = 1  # type: ignore[attr-defined]
    assert api.post(S + "resend", headers=h, json=value).status_code == 429
    assert len(sent) == 1


def test_scope(api: TestClient, db: Session) -> None:
    from app.models.account import FOUNDER_ACCOUNT_ID, GUEST_ACCOUNT_ID, Account, SupportGrant
    from app.models.scene import Scene

    h, _, _ = person(api, db, "admin")
    _, _, org = person(api, db)
    _, _, other = person(api, db)
    for target in (FOUNDER_ACCOUNT_ID, GUEST_ACCOUNT_ID, uuid4()):
        assert (
            api.post(
                S + "customer", headers=h, json={**WHY, "organizationId": str(target)}
            ).status_code
            == 404
        )
    scene = Scene(name="Sample", owner_id=org)
    db.add(scene)
    db.flush()
    grant = SupportGrant(
        owner_id=other,
        scene_id=scene.id,
        reason="support",
        expires_at=utcnow() + timedelta(hours=24),
    )
    db.add(grant)
    db.commit()
    value = dict(**WHY, organizationId=str(org), placeId=str(scene.id))
    assert api.post(S + "visit", headers=h, json=value).status_code == 404
    assert (
        api.post(S + "visit", headers=h, json=value | {"organizationId": str(other)}).status_code
        == 404
    )
    # A grant follows neither a moved place nor another place in that tenant.
    db.add(Scene(owner_id=other, name="Other"))
    db.commit()
    assert (
        api.post(S + "visit", headers=h, json=value | {"organizationId": str(other)}).status_code
        == 404
    )
    grant.owner_id = org
    scene.deleted_at = utcnow()
    db.commit()
    assert api.post(S + "visit", headers=h, json=value).status_code == 404
    scene.deleted_at = None
    customer = db.get_one(Account, org)
    customer.suspended_at = utcnow()
    db.commit()
    assert api.post(S + "visit", headers=h, json=value).status_code == 403
    customer.suspended_at = None
    customer.deleted_at = utcnow()
    db.commit()
    assert api.post(S + "visit", headers=h, json=value).status_code == 404


def test_storage_scope(api: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services import usage

    monkeypatch.delattr(usage, "stored_bytes", raising=False)
    from app.models import BundleSegment, Capture, CaptureFile
    from app.models.enums import CaptureKind, UploadStatus
    from app.models.scan_request import ScanRequest
    from app.models.scene import Scene, SceneScan

    h, _, _ = person(api, db, "operator")
    _, _, org = person(api, db)
    _, _, other = person(api, db)
    for owner in (org, other):
        capture = Capture(owner_id=owner, name="Field", slug=uuid4().hex, kind=CaptureKind.VIDEO)
        scene = Scene(name="Home", owner_id=owner)
        db.add_all([capture, scene])
        db.flush()
        scan = SceneScan(scene_id=scene.id)
        db.add(scan)
        db.flush()
        for status in (UploadStatus.IN_PROGRESS, UploadStatus.ABORTED):
            db.add_all(
                [
                    CaptureFile(
                        capture_id=capture.id,
                        status=status,
                        storage_key=uuid4().hex,
                        bytes=100,
                        filename="photo",
                    ),
                    BundleSegment(
                        bundle_id=scan.id,
                        status=status,
                        storage_key=uuid4().hex,
                        bytes=200,
                        members=[],
                    ),
                ]
            )
        stale = utcnow() - timedelta(days=100)
        for status in (UploadStatus.IN_PROGRESS, UploadStatus.COMPLETE):
            db.add(
                CaptureFile(
                    capture_id=capture.id,
                    status=status,
                    storage_key=uuid4().hex,
                    bytes=25,
                    filename="old",
                    updated_at=stale,
                )
            )
        for options in (
            {"video_received_at": utcnow()},
            {"video_upload_id": "active"},
            {},
            {"video_upload_id": "inactive", "updated_at": stale},
            {"video_upload_id": "expired", "created_at": stale},
        ):
            db.add(
                ScanRequest(
                    email="sample@example.com",
                    name="Visit",
                    owner_id=owner,
                    video_bytes=300,
                    **options,
                )
            )
    db.commit()
    result = api.post(S + "customer", headers=h, json=dict(**WHY, organizationId=str(org))).json()
    assert result["storageBytes"] == 925 and not result["adjustments"]


def test_session_bound(api: TestClient, db: Session) -> None:
    from app.models.signin import SigninLink
    from app.services.errors import ForbiddenError
    from app.services.staff import check_session

    _, actor, _ = person(api, db, "admin")
    _, other, _ = person(api, db)
    link = db.scalars(select(SigninLink).where(SigninLink.person_id == actor)).one()
    row = db.scalars(select(SigninSession).where(SigninSession.subject == link.subject)).one()
    check_session(db, actor, row.sid, "totp")
    for who, sid, method in (
        (other, row.sid, "totp"),
        (actor, "missing", "totp"),
        (actor, row.sid, "backup"),
    ):
        with pytest.raises(ForbiddenError):
            check_session(db, who, sid, method)
    for field, invalid in (("revoked", True), ("hosted", False)):
        setattr(link, field, invalid)
        with pytest.raises(ForbiddenError):
            check_session(db, actor, row.sid, "totp")
        setattr(link, field, not invalid)
    row.expires_at = utcnow()
    with pytest.raises(ForbiddenError):
        check_session(db, actor, row.sid, "totp")
    row.expires_at = utcnow() + timedelta(days=1)
    db.get_one(Person, actor).deleted_at = utcnow()
    with pytest.raises(ForbiddenError):
        check_session(db, actor, row.sid, "totp")


@pytest.mark.usefixtures("end_sessions")
def test_recovery_guards(api: TestClient, db: Session) -> None:
    from app.models.account import Account, Membership
    from app.models.signin import SigninPolicy

    h, _, _ = person(api, db, "admin")
    _, who, _ = person(api, db)
    _, staff, home = person(api, db, "operator")
    team = Account(name="Team", kind="team", owner_required=True)
    db.add(team)
    db.flush()
    db.add_all(
        [
            Membership(account_id=team.id, person_id=who, role="viewer"),
            Membership(account_id=team.id, person_id=staff, role="viewer"),
            SigninPolicy(account_id=team.id, require_two=True),
        ]
    )
    db.commit()
    value = dict(**WHY, organizationId=str(team.id), personId=str(who))
    assert api.post(S + "assign", headers=h, json=value).status_code == 409
    assert (
        api.post(
            S + "retire",
            headers=h,
            json=value
            | {"reason": "suspension", "personId": str(staff), "organizationId": str(home)},
        ).status_code
        == 409
    )


def test_staff_upgrade(engine: Engine) -> None:
    from pathlib import Path

    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy.exc import IntegrityError

    import app
    from tests.test_place_migration import load

    migration = load(
        str(Path(app.__file__).resolve().parents[1] / "alembic/versions/0081_staff.py")
    )
    with engine.connect() as db, Operations.context(MigrationContext.configure(db)):
        migration.downgrade()
        who = uuid4()
        db.execute(
            text("INSERT INTO people(id,principal_id,created_at) VALUES (:id,:key,now())"),
            dict(id=who, key=uuid4().hex),
        )
        migration.upgrade()
        assert db.scalar(text("SELECT count(*) FROM staff")) == 0

        def add(person: UUID, role: str) -> None:
            db.execute(
                text("INSERT INTO staff(person_id,role) VALUES (:id,:role)"),
                dict(id=person, role=role),
            )

        for target, role in ((who, "owner"), (uuid4(), "support")):
            with pytest.raises(IntegrityError), db.begin_nested():
                add(target, role)
        add(who, "admin")
        with pytest.raises(IntegrityError), db.begin_nested():
            add(who, "support")
        db.execute(text("DELETE FROM people WHERE id=:id"), dict(id=who))
        assert db.scalar(text("SELECT count(*) FROM staff")) == 0


def test_generated_meter(api: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.models.account import Account

    h, _, _ = person(api, db, "admin")
    member, _, org = person(api, db)

    def record(size: object) -> None:
        state = {"generated_bytes": size}
        if "billing_state" in Account.__table__.columns:
            from sqlalchemy import update

            db.execute(update(Account).where(Account.id == org).values(billing_state=state))
            db.commit()
        else:
            monkeypatch.setattr(Account, "billing_state", state, raising=False)

    record(2381)
    value = dict(**WHY, organizationId=str(org))

    def detail() -> int | None:
        result = api.post(S + "customer", headers=h, json=value).json()
        assert result["adjustments"] is False
        measured: int | None = result["generatedBytes"]
        return measured

    assert detail() is None
    api.app.state.settings.billing = "test"  # type: ignore[attr-defined]
    assert detail() == 2381
    assert "generated" not in api.get(V + "/people/me", headers=member).text
    record(0)
    assert detail() == 0
    for bad in (True, -1):
        record(bad)
        assert detail() is None


def test_hosted_freshness_requires_context() -> None:
    from app.api.gate import Caller
    from app.api.v1.account import require_fresh_sign_in
    from app.services.errors import ForbiddenError

    with pytest.raises(ForbiddenError):
        require_fresh_sign_in(
            Caller("customer", None, signin_session="hosted", auth_time=int(utcnow().timestamp()))
        )


@pytest.mark.parametrize("deleted", [False, True])
def test_paused_devices(api: TestClient, db: Session, deleted: bool) -> None:
    import secrets

    from app.models.account import Account
    from app.models.scene import Scene
    from tests.test_team_exit import state

    s = state(api).settings
    s.livekit_url, s.livekit_api_key, s.livekit_api_secret, s.browser_camera = (
        "ws://127.0.0.1",
        secrets.token_hex(),
        secrets.token_hex(),
        "on",
    )
    member, _, org = person(api, db)
    a, b = Scene(owner_id=org, name="Field", phone_owned=True), Scene(owner_id=org, name="Barn")
    db.add_all([a, b])
    db.commit()

    def pair(scene: Scene) -> Headers:
        return bearer(api.post(V + f"/scenes/{scene.id}/tapo", headers=member).json()["code"])

    bridge = bearer(api.post(V + "/tapo/exchange", headers=pair(a)).json()["token"])
    code = pair(b)
    start = V + f"/places/{a.id}/browser-camera"
    sensor = api.post(start, headers=member, json={"device": secrets.token_urlsafe(16)}).json()[
        "sensorId"
    ]
    upload = api.post(
        start + "/" + sensor + "/recordings",
        headers=member,
        json={"startedAt": utcnow().isoformat(), "durationS": 3},
    ).json()
    progress = V + "/captures/" + upload["captureId"] + "/upload-progress"
    body = {"fraction": 0.5, "confirmedBytes": 5, "bytesPerSecond": 1}
    owner = db.get_one(Account, org)
    if deleted:
        owner.deleted_at = utcnow()
    else:
        owner.suspended_at = utcnow()
    db.commit()
    assert api.post(V + "/tapo/lease", headers=bridge).status_code == 403
    assert api.post(V + "/tapo/exchange", headers=code).status_code == 403
    reply = api.post(progress, headers=bearer(upload["token"]), json=body)
    assert reply.status_code == 403 and not reply.headers.get("X-Handoff-Token")
    assert api.post(
        V + f"/scenes/{a.id}/token", headers=member, json={"role": "viewer"}
    ).status_code == (401 if deleted else 403)
    owner.deleted_at = owner.suspended_at = None
    db.commit()
    assert api.post(progress, headers=bearer(upload["token"]), json=body).is_success
    assert api.post(V + "/tapo/exchange", headers=code).is_success


def test_paused_recovery(api: TestClient, db: Session, end_sessions: None, sent: list[str]) -> None:
    from app.models.account import Account, Membership
    from tests.test_team_exit import state

    staff, _, _ = person(api, db, "admin")
    m, who, org = person(api, db)
    _, other, _ = person(api, db)

    class Adapter:
        def adjust(self, *args: object) -> None:
            pass

    state(api).staff_billing = Adapter()
    state(api).settings.billing = "test"
    inv = api.post(
        V + "/invites", headers=m, json={"email": "new@example.com", "role": "editor"}
    ).json()["id"]
    team = Account(name="Team", kind="team", owner_required=True, suspended_at=utcnow())
    db.add(team)
    db.flush()
    db.add(Membership(account_id=team.id, person_id=other, role="admin"))
    db.commit()
    base = {**WHY, "organizationId": str(org)}
    assert api.post(S + "suspend", headers=staff, json=base).is_success
    assert api.post(S + "resend", headers=staff, json={**base, "inviteId": inv}).status_code == 403
    for action in ("credit", "refund"):
        assert api.post(
            S + action, headers=staff, json={**base, "amount": 5, "reference": str(uuid4())}
        ).is_success
    assert api.post(
        S + "assign",
        headers=staff,
        json={"reason": "suspension", "organizationId": str(team.id), "personId": str(other)},
    ).is_success
    assert api.post(
        S + "retire", headers=staff, json={**base, "reason": "suspension", "personId": str(who)}
    ).is_success
    db.refresh(team)
    assert team.suspended_at and not team.owner_required


@pytest.mark.parametrize("support", [True, False])
def test_resend_delivery(api: TestClient, db: Session, sent: list[str], support: bool) -> None:
    from app.services.errors import ConflictError
    from tests.test_team_exit import state

    agent, actor, _ = person(api, db, "support")
    h, _, org = person(api, db)
    invited, who, _ = person(api, db)
    email = db.get_one(Person, who).email
    invite = api.post(V + "/invites", headers=h, json={"email": email, "role": "editor"}).json()[
        "id"
    ]

    class Failed:
        def send(self, *args: object) -> None:
            raise ConflictError("Unavailable.")

    state(api).invite_sender = Failed()
    response = (
        api.post(
            S + "resend",
            headers=agent,
            json={**WHY, "organizationId": str(org), "inviteId": invite},
        )
        if support
        else api.post(V + "/invites/" + invite + "/resend", headers=h)
    )
    assert response.status_code == 409
    assert not [e for e in events(db, actor) if e.action == "staff.resend"]
    assert api.post(V + "/invites/accept", headers=invited, json={"token": sent[0]}).is_success


def test_staff_activity_privacy(api: TestClient, db: Session) -> None:
    h, _, org = person(api, db)
    db.add(
        AuditEvent(
            account_id=org,
            actor_kind="staff",
            actor_id=uuid4(),
            action="staff.customer",
            ip="192.0.2.1",
            user_agent="Browser",
        )
    )
    db.commit()
    for suffix in ("", ".csv", "?labels=true", ".csv?labels=true"):
        response = api.get(V + "/activity" + suffix, headers=h)
        assert "staff.customer" in response.text
        assert "192.0.2.1" not in response.text and "Browser" not in response.text


def test_find_limits(api: TestClient, db: Session) -> None:
    agent, actor, _ = person(api, db, "support")
    _, who, org = person(api, db)
    customer = db.get_one(Person, who)
    customer.name = "Maple"
    db.commit()

    def find(query: str) -> int:
        return api.post(S + "find", headers=agent, json={**WHY, "query": query}).status_code

    assert find("Ma") == 422
    assert customer.email and find(customer.email) == 200
    assert find(str(org)) == find("Map") == find("Maple") == 200
    detail = events(db, actor)[-1].detail
    assert str(detail["count"]) == "1" and len(detail["queryHash"]) == 64
    assert "map" not in str(detail).lower()


def test_live_boundary(api: TestClient) -> None:
    import hashlib

    from app.api.gate import live_service_key
    from tests.test_team_exit import state

    s = state(api).settings
    s.api_service_keys = None
    with pytest.raises(RuntimeError, match="STAFF_LOGIN"):
        create_app(s)
    s.api_service_keys = (
        "live=" + hashlib.sha256(live_service_key(s.api_write_token).encode()).hexdigest()
    )
    with pytest.raises(RuntimeError, match="STAFF_LOGIN"):
        create_app(s)
    machine_key = uuid4().hex
    s.api_service_keys = "live=" + hashlib.sha256(machine_key.encode()).hexdigest()
    assert api.get(V + "/scenes", headers=bearer(machine_key)).is_success
    for key in ("Origin", "Sec-Fetch-Mode", "Sec-Fetch-Site", "Referer"):
        assert (
            api.get(V + "/scenes", headers=bearer(machine_key) | {key: "cors"}).status_code == 403
        )


def test_retirement_queue(api: TestClient, db: Session, end_sessions: None) -> None:
    from app.models.privacy import AccountErasure
    from app.models.signin import SigninLink
    from tests.test_team_exit import state

    staff, _, _ = person(api, db, "admin")
    _, who, key = person(api, db)
    state(api).settings.data_export = True
    subject = db.scalars(
        select(SigninLink.subject).where(SigninLink.person_id == who, SigninLink.hosted)
    ).one()
    assert api.post(
        S + "retire",
        headers=staff,
        json={"organizationId": str(key), "personId": str(who), "reason": "suspension"},
    ).is_success
    assert db.get_one(AccountErasure, key).subject == subject
