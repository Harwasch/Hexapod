from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy import Engine, event, select, update
from sqlalchemy.orm import Session

from app.api.deps import _db
from app.config import Settings
from app.main import create_app
from app.models.account import (
    Account,
    AuditEvent,
    Membership,
    OrganizationInvite,
    Person,
    PlaceShare,
)
from app.models.base import utcnow
from app.models.scene import Scene
from app.services import customer_auth
from tests.test_scan_lockdown import _Jwks, bearer, token

V = "/api/v1"
Headers = dict[str, str]


def test_switch_keeps_legacy_surface() -> None:
    settings = Settings(_env_file=None)
    assert not settings.organizations
    assert "/api/v1/organizations" not in create_app(settings).openapi()["paths"]
    settings.organizations = True
    assert "/api/v1/organizations" in create_app(settings).openapi()["paths"]


@pytest.fixture
def api(engine: Engine, db: Session, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    settings = Settings(
        _env_file=None,
        organizations=True,
        api_write_token=uuid4().hex,
        customer_auth_base_url="https://example.com",
        customer_auth_issuer="https://example.com",
        api_warm_start=False,
    )
    app = create_app(settings)
    monkeypatch.setattr(customer_auth, "_jwks", lambda url: _Jwks())

    def session() -> Iterator[Session]:
        with Session(engine, expire_on_commit=False) as made:
            yield made

    # The common fixture preserves founder and guest accounts. Isolate identities
    # as well so that each startup checks just this test's legacy bindings.
    from sqlalchemy import delete

    db.execute(delete(Person))
    db.commit()
    app.dependency_overrides[_db] = session
    with TestClient(app) as client:
        yield client


def login(
    api: TestClient, name: str, verified: object = True, subject: str | None = None
) -> Headers:
    h = bearer(
        token(
            subject or str(uuid4()),
            email=f"{name}@example.com",
            emailVerified=verified,
            auth_time=int(utcnow().timestamp()),
            iss="https://example.com",
            aud="https://example.com",
        )
    )
    assert api.post(V + "/me/age", headers=h, json={"confirmed": True}).is_success
    return h


def profile(api: TestClient, h: Headers) -> dict[str, Any]:
    r = api.get(V + "/people/me", headers=h)
    assert r.status_code == 200, r.text
    return dict(r.json())


def team(api: TestClient, h: Headers) -> Headers:
    r = api.post(V + "/organizations", headers=h, json={"name": "Team"})
    assert r.status_code == 200, r.text
    return h | {"X-Organization": r.json()["id"]}


def test_identity_selection_and_deletion(api: TestClient, db: Session, sent: list[str]) -> None:
    a = login(api, "a")
    p = profile(api, a)
    home = p["organization"]["id"]
    assert p["organization"]["role"] == "owner" and p["email"] == "a@example.com"
    assert db.get_one(Person, UUID(p["id"])).age_confirmed_at
    assert api.patch(V + "/people/me", headers=a, json={"name": "Ada"}).json()["name"] == "Ada"
    t = team(api, a)
    assert profile(api, a)["organization"]["id"] == home
    assert profile(api, t)["organization"]["id"] == t["X-Organization"]
    assert len(api.get(V + "/organizations", headers=a).json()) == 2
    assert (
        api.get(
            V + "/me", headers=login(api, "b") | {"X-Organization": t["X-Organization"]}
        ).status_code
        == 404
    )
    assert api.get(V + "/me", headers=a | {"X-Organization": "bad"}).status_code == 404
    assert api.delete(V + "/me", headers=t).status_code == 409
    assert api.get(V + "/me", headers=a | {"X-Organization": home}).status_code == 200
    assert profile(api, a)["organization"]["id"] == home
    issue(api, t, "remaining")
    assert accept(api, login(api, "remaining"), sent[-1]).is_success
    assert api.delete(V + "/me", headers=a).status_code == 409
    assert api.get(V + "/memberships", headers=t).json()[0]["id"] == p["id"]
    assert (
        api.get(
            V + "/memberships",
            headers=bearer(api.app.state.settings.api_write_token),  # type: ignore[attr-defined]
        ).status_code
        == 403
    )


@pytest.fixture
def sent(api: TestClient) -> list[str]:
    delivered: list[str] = []

    class Mail:
        def send(self, email: str, secret: str) -> None:
            assert email.endswith("@example.com")
            delivered.append(secret)

    api.app.state.invite_sender = Mail()  # type: ignore[attr-defined]
    return delivered


def issue(api: TestClient, h: Headers, name: str, role: str = "viewer") -> str:
    r = api.post(V + "/invites", headers=h, json={"role": role, "email": name + "@example.com"})
    assert r.status_code == 200, r.text
    assert "token" not in r.text.lower()
    return str(r.json()["id"])


def accept(api: TestClient, h: Headers, secret: str) -> Response:
    return api.post(V + "/invites/accept", headers=h, json={"token": secret})


def test_invites(api: TestClient, sent: list[str], db: Session) -> None:
    a = team(api, login(api, "a"))
    b = login(api, "b")
    i = issue(api, a, "B")
    first = sent[-1]
    row = db.get_one(OrganizationInvite, UUID(i))
    assert row.token_hash != first and timedelta(days=6) < row.expires_at - utcnow() <= timedelta(
        days=7
    )
    assert accept(api, a, first).status_code == 404
    subject = str(uuid4())
    for verified in (False, "false", 1):
        assert accept(api, login(api, "b", verified, subject), first).status_code == 404
    path = V + "/invites/" + i
    assert api.post(path + "/resend", headers=b).status_code == 404
    assert api.post(path + "/resend", headers=a).status_code == 200
    assert accept(api, b, first).status_code == 404
    assert api.delete(path, headers=a).status_code == 204
    assert accept(api, b, sent[-1]).status_code == 404
    i = issue(api, a, "b")
    db.execute(
        update(OrganizationInvite)
        .where(OrganizationInvite.id == UUID(i))
        .values(expires_at=utcnow())
    )
    db.commit()
    assert accept(api, b, sent[-1]).status_code == 404
    issue(api, a, "b")
    assert accept(api, b, sent[-1]).json()["role"] == "viewer"
    assert accept(api, b, sent[-1]).status_code == 404
    b["X-Organization"] = a["X-Organization"]
    assert api.get(V + "/memberships", headers=b).status_code == 403
    assert api.post(V + "/places/pairing", headers=b, json={}).status_code == 403
    assert api.post(V + "/organization/leave", headers=b).status_code == 204
    assert (
        api.get(V + "/me", headers=b | {"X-Organization": a["X-Organization"]}).status_code == 404
    )


def test_owner_and_admin(api: TestClient, sent: list[str]) -> None:
    a = team(api, login(api, "a"))
    b = login(api, "b")
    owner = V + "/memberships/" + profile(api, a)["id"]
    assert api.delete(owner, headers=a).status_code == 409
    assert api.patch(owner, headers=a, json={"role": "viewer"}).status_code == 409
    assert api.post(V + "/organization/leave", headers=a).status_code == 409
    issue(api, a, "b", "admin")
    assert accept(api, b, sent[-1]).is_success
    b["X-Organization"] = a["X-Organization"]
    assert api.get(V + "/activity", headers=b).status_code == 200
    assert api.delete(owner, headers=b).status_code == 403
    assert api.patch(owner, headers=b, json={"role": "admin"}).status_code == 403
    assert (
        api.patch(V + "/organization", headers=b, json={"linksAllowed": False}).status_code == 403
    )
    member = V + "/memberships/" + profile(api, b)["id"]
    assert api.patch(member, headers=b, json={"role": "owner"}).status_code == 403
    assert (
        api.post(
            V + "/invites", headers=b, json={"role": "owner", "email": "c@example.com"}
        ).status_code
        == 403
    )
    i = issue(api, a, "c", "owner")
    assert api.post(V + f"/invites/{i}/resend", headers=b).status_code == 403
    assert api.delete(V + f"/invites/{i}", headers=b).status_code == 403
    assert api.patch(member, headers=a, json={"role": "editor"}).json()["role"] == "editor"
    assert api.delete(member, headers=a).status_code == 204
    assert (
        api.get(V + "/scenes", headers=b | {"X-Organization": a["X-Organization"]}).status_code
        == 404
    )


def parallel(
    engine: Engine, left: Callable[[], Response], right: Callable[[], Response]
) -> list[int]:
    # Both requests must have checked out distinct Postgres connections before either locks the team.
    barrier = Barrier(2)
    seen = set()

    def wait(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        if "FROM accounts" in statement and "FOR UPDATE" in statement and conn not in seen:
            seen.add(conn)
            barrier.wait(timeout=15)

    event.listen(engine, "before_cursor_execute", wait)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(fn) for fn in (left, right)]
            codes = sorted(r.result().status_code for r in results)
        assert len(seen) == 2
        return codes
    finally:
        event.remove(engine, "before_cursor_execute", wait)


def test_concurrent_owners_and_invites(
    api: TestClient, engine: Engine, sent: list[str], db: Session
) -> None:
    a = team(api, login(api, "a"))
    b = login(api, "b")
    issue(api, a, "b", "owner")

    def join() -> Response:
        return accept(api, b, sent[-1])

    assert parallel(engine, join, join) == [200, 404]
    b["X-Organization"] = a["X-Organization"]
    path = V + "/organization/leave"
    assert parallel(
        engine, lambda: api.post(path, headers=a), lambda: api.post(path, headers=b)
    ) == [204, 409]
    owners = db.scalars(
        select(Membership).where(Membership.account_id == UUID(a["X-Organization"]))
    ).all()
    assert len(owners) == 1 and owners[0].role == "owner"


def test_concurrent_accept_remove(api: TestClient, engine: Engine, sent: list[str]) -> None:
    a = team(api, login(api, "a"))
    b = login(api, "b")
    issue(api, a, "b")
    assert accept(api, b, sent[-1]).is_success
    path = V + "/memberships/" + profile(api, b)["id"]
    issue(api, a, "b", "editor")
    codes = parallel(engine, lambda: accept(api, b, sent[-1]), lambda: api.delete(path, headers=a))
    assert codes in ([204, 404], [204, 409])
    assert (
        api.get(V + "/scenes", headers=b | {"X-Organization": a["X-Organization"]}).status_code
        == 404
    )
    assert accept(api, b, sent[-1]).status_code == 404


def test_entitlements_and_suspension(api: TestClient, db: Session) -> None:
    a = login(api, "a")
    t = team(api, a)
    settings = api.app.state.settings  # type: ignore[attr-defined]
    assert api.get(V + "/entitlements", headers=t).json() == dict(
        plan="default",
        ownedTeams=3,
        seats=None,
        storageBytes=None,
        dailyBuilds=settings.customer_daily_builds,
        dailyScans=settings.customer_daily_scans,
        places=settings.customer_max_places,
        activityLog=True,
        sso=False,
    )
    org = db.get_one(Account, UUID(t["X-Organization"]))
    org.suspended_at = utcnow()
    db.commit()
    assert api.get(V + "/scenes", headers=t).is_success
    assert api.patch(V + "/organization", headers=t, json={"name": "X"}).status_code == 403
    assert (
        api.post(
            V + "/invites", headers=t, json={"email": "b@example.com", "role": "editor"}
        ).status_code
        == 403
    )


def test_shares_and_links(api: TestClient, db: Session) -> None:
    a = team(api, login(api, "a"))
    b = login(api, "b")
    unverified = login(api, "b", False)
    owner = UUID(a["X-Organization"])
    place = Scene(owner_id=owner, name="Garden")
    other = Scene(owner_id=owner, name="Private")
    db.add_all([place, other])
    db.commit()
    path = V + f"/places/{place.id}"
    read = V + f"/scenes/{place.id}"
    share = path + "/shares"
    assert (
        api.post(share, headers=a, json={"email": "b@example.com", "role": "admin"}).status_code
        == 422
    )
    for role in ("viewer", "editor"):
        r = api.post(share, headers=a, json={"email": "b@example.com", "role": role})
        assert r.status_code == 200, r.text
        assert api.get(read, headers=unverified).status_code == 404
        assert api.get(read, headers=b).is_success
        assert str(place.id) not in api.get(V + "/scenes", headers=b).text
        assert api.get(V + f"/scenes/{other.id}", headers=b).status_code == 404
        assert api.get(share, headers=b).status_code == 404
        assert api.get(path + "/keys", headers=b).status_code == 404
        assert api.get(read, headers=b | {"X-Organization": str(owner)}).status_code == 404
        assert api.patch(read, headers=b, json={"keepImproving": True}).is_success == (
            role == "editor"
        )
        assert api.delete(share + "/" + r.json()["id"], headers=a).status_code == 204
        assert api.get(read, headers=b).status_code == 404

    def link() -> Response:
        return api.post(
            path + "/links",
            headers=a,
            json={"days": 7},
        )

    def redeem(secret: str) -> Response:
        return api.post(V + "/shares/open", json={"token": secret})

    data = link().json()
    secret = data["token"]
    assert len(secret) == 43 and secret not in api.get(share, headers=a).text
    opened = redeem(secret)
    assert opened.status_code == 200, opened.text
    h = bearer(opened.json()["bearer"])
    assert redeem(secret).json()["bearer"] != h["Authorization"].split()[1]
    assert api.get(read, headers=h).is_success
    assert api.get(V + "/scenes", headers=h).status_code in (403, 404)
    assert api.get(V + f"/scenes/{other.id}", headers=h).status_code in (403, 404)
    assert api.patch(read, headers=h, json={"keepImproving": True}).status_code in (403, 404)
    assert api.delete(share + "/" + data["id"], headers=a).is_success
    assert api.get(read, headers=h).status_code in (401, 404)
    data = link().json()
    db.execute(
        update(PlaceShare).where(PlaceShare.id == UUID(data["id"])).values(expires_at=utcnow())
    )
    db.commit()
    assert redeem(data["token"]).status_code == 404
    data = link().json()
    assert api.patch(V + "/organization", headers=a, json={"linksAllowed": False}).is_success
    assert link().status_code == 403
    assert redeem(data["token"]).status_code == 404


def test_activity_is_scoped_and_content_free(api: TestClient, db: Session, sent: list[str]) -> None:
    a = login(api, "a")
    home = profile(api, a)["organization"]["id"]
    t = team(api, a)
    place = Scene(owner_id=UUID(t["X-Organization"]), name="Private")
    db.add(place)
    db.commit()
    path = V + f"/places/{place.id}"
    issue(api, t, "z")
    key = api.post(
        path + "/keys", headers=t, json={"label": "Private", "scopes": ["place:read"]}
    ).json()
    assert api.delete(path + "/keys/" + key["id"], headers=t).is_success
    grant = api.post(path + "/support", headers=t, json={"reason": "Private"}).json()
    assert api.delete(path + "/support/" + grant["id"], headers=t).is_success
    assert api.delete(path, headers=t).is_success
    log = api.get(V + "/activity", headers=t)
    assert log.status_code == 200
    assert "X-Organization" in log.headers["vary"] and "no-store" in log.headers["cache-control"]
    for sensitive in (sent[-1], key["key"], "Private", "z@example.com"):
        assert sensitive not in log.text
    actions = {e["action"] for e in log.json()}
    assert {
        "key.issued",
        "key.revoked",
        "support.granted",
        "support.revoked",
        "place.deleted",
        "invite.sent",
    } <= actions
    filtered = api.get(V + "/activity?action=key.issued", headers=t).json()
    assert len(filtered) == 1 and filtered[0]["actorId"] == profile(api, t)["id"]
    csv = api.get(V + "/activity.csv?action=key.issued", headers=t)
    assert csv.headers["content-type"].startswith("text/csv")
    assert "key.issued" in csv.text and "key.revoked" not in csv.text
    assert key["id"] not in api.get(V + "/activity", headers=a | {"X-Organization": home}).text
    assert db.scalar(select(AuditEvent).where(AuditEvent.target_id == UUID(key["id"])))


def checked_operations(operations: dict[tuple[str, str], Any]) -> dict[tuple[str, str], str]:
    from pathlib import Path

    policy = {}
    for line in Path("tests/organization_routes.txt").read_text().splitlines():
        rank, m, p = line.split()
        policy[m, p] = rank
    assert operations.keys() == policy.keys()
    assert len(operations) == 498
    return policy


def test_every_operation_by_role_and_place(
    api: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:

    from fastapi import Request
    from starlette.routing import compile_path

    from app.api import gate
    from app.models import Capture, Site
    from app.models.enums import CaptureKind
    from app.models.scene import SceneScan
    from app.services.errors import ForbiddenError, NotFoundError
    from tests.test_scan_lockdown import fill, routes

    operations = {(m, p): route for m, p, route in routes(api)}
    policy = checked_operations(operations)
    settings = api.app.state.settings  # type: ignore[attr-defined]
    settings.customer_daily_builds = 1000
    tenants = [Account() for _ in range(4)]
    db.add_all(tenants)
    db.flush()
    own, _other, shared, editable = [org.id for org in tenants]
    locations = []
    for org in tenants:
        scene = Scene(owner_id=org.id, name="Test")
        db.add(scene)
        db.flush()
        scan = SceneScan(scene_id=scene.id)
        db.add(scan)
        db.flush()
        site = Site(
            owner_id=org.id,
            slug=uuid4().hex,
            name="Site",
            boundary="SRID=4326;MULTIPOLYGON(((0 0,0 1,1 1,1 0,0 0)))",
            centroid="SRID=4326;POINT(0.5 0.5)",
        )
        capture = Capture(owner_id=org.id, slug=uuid4().hex, name="Capture", kind=CaptureKind.VIDEO)
        db.add_all([site, capture])
        db.flush()
        locations.append((org.id, scene.id, scan.id, site.id, capture.id))
    db.add(
        PlaceShare(
            scene_id=locations[-2][1], account_id=shared, email="share@example.com", role="viewer"
        )
    )
    db.add(
        PlaceShare(
            scene_id=locations[-1][1], account_id=editable, email="share@example.com", role="editor"
        )
    )
    who = Person(principal_id=uuid4().hex, email="share@example.com")
    db.add(who)
    db.commit()
    ranks = ["viewer", "editor", "admin", "owner"]
    walked = 0
    edits = {
        "PATCH /places/{scene_id}",
        "PATCH /scenes/{scene_id}",
        "POST /scenes/{scene_id}/build",
        "GET /scenes/{scene_id}/scans/{scan_id}/improve-options",
        "POST /scenes/{scene_id}/scans/{scan_id}/improve",
        "POST /places/{scene_id}/scenes/{group}/pose",
        "POST /places/{scene_id}/placements/{batch}/undo",
        "PUT /scenes/{scene_id}/sensors/{sensor_id}/calibration",
        "DELETE /places/{scene_id}/scans/{scan_id}",
        "DELETE /scenes/{scene_id}/scans/{scan_id}",
        "POST /places/{scene_id}/scans/{scan_id}/restore",
        "POST /scenes/{scene_id}/scans/{scan_id}/restore",
    }
    for role in [*ranks, "link"]:

        def identify(*args: object, role: str = role) -> gate.Caller:
            if role == "link":
                return gate.Caller("customer", shared, role="viewer", shared_place=locations[-2][1])
            return gate.Caller("customer", own, person_id=who.id, role=role, email=who.email)

        monkeypatch.setattr(gate, "identify", identify)
        for (method, path), route in operations.items():
            minimum = policy[method, path]
            for tenant_id, place, visit, site_id, capture_id in locations:
                walked += 1
                if minimum == "docs":
                    assert api.get(path, follow_redirects=False).status_code in (200, 307)
                    continue
                ids = {
                    "site_id": str(site_id),
                    "capture_id": str(capture_id),
                    "scene_id": str(place),
                    "place_id": str(place),
                    "scan_id": str(visit),
                    "bundle_id": str(visit),
                }
                concrete = fill(path, ids)
                match = compile_path(path)[0].fullmatch(concrete)
                assert match
                params = match.groupdict()
                req = Request(
                    {
                        "type": "http",
                        "app": api.app,
                        "route": route,
                        "path": concrete,
                        "method": method,
                        "headers": [],
                        "path_params": params,
                    }
                )
                allowed = minimum == "public" or (
                    role in ranks and minimum in ranks and ranks.index(role) >= ranks.index(minimum)
                )
                if role == "link" or (tenant_id != own and params.keys() & ids.keys()):
                    allowed = (
                        (tenant_id == shared or (tenant_id == editable and role != "link"))
                        and minimum == "viewer"
                        and "scene_id" in params
                        and not any(
                            k in path
                            for k in (
                                "/agent",
                                "/draw",
                                "/alerts",
                                "/sim/",
                                "/improve-options",
                                "/placement-attempts",
                            )
                        )
                    )
                    if tenant_id == editable and role != "link":
                        template = path.split("/v1", 1)[1].replace("{place_id}", "{scene_id}")
                        allowed |= f"{method} {template}" in edits
                try:
                    gate._judge(req, settings, lambda: db)  # type: ignore[arg-type]
                    actual = True
                except (ForbiddenError, NotFoundError):
                    actual = False
                assert actual == allowed, (method, path, role, tenant_id)
    assert walked == 498 * 5 * 4


def test_switch_defaults_and_console(caplog: pytest.LogCaptureFixture) -> None:
    from app.services.invite_mail import ConsoleSender

    settings = Settings(_env_file=None)
    assert settings.billing == "off"
    assert not any(
        (
            settings.organizations,
            settings.auth_self_hosted,
            settings.data_export,
            settings.staff_login,
            settings.sso,
            settings.scim,
            settings.legal_live,
        )
    )
    secret = uuid4().hex
    with caplog.at_level("INFO"):
        ConsoleSender().send("a@example.com", secret)
    assert caplog.records and secret not in caplog.text and "a@example.com" not in caplog.text


def test_link_race_and_suspension(api: TestClient, db: Session, engine: Engine) -> None:
    h = team(api, login(api, "a"))
    org = db.get_one(Account, UUID(h["X-Organization"]))
    scene = Scene(owner_id=org.id, name="Test")
    db.add(scene)
    db.commit()
    path = V + f"/places/{scene.id}/links"

    def create() -> str:
        r = api.post(path, headers=h, json={"days": 7})
        return str(r.json()["token"])

    secret = create()

    def open_once() -> Response:
        return api.post(V + "/shares/open", json={"token": secret})

    assert parallel(engine, open_once, open_once) == [200, 200]
    secret = create()
    view = bearer(open_once().json()["bearer"])
    org.suspended_at = utcnow()
    db.commit()
    assert api.get(V + f"/scenes/{scene.id}", headers=view).status_code == 401
    assert api.post(path, headers=h, json={"days": 7}).status_code == 403


def test_support_visits_and_bulk_revocations(api: TestClient, db: Session) -> None:
    h = login(api, "owner")
    owner = UUID(profile(api, h)["organization"]["id"])
    place = Scene(owner_id=owner, name="Desk")
    db.add(place)
    db.commit()
    path = V + f"/places/{place.id}"
    assert api.post(
        path + "/keys", headers=h, json={"label": "test", "scopes": ["place:read"]}
    ).is_success
    assert api.post(path + "/support", headers=h, json={"reason": "test"}).is_success
    operator = bearer(api.app.state.settings.api_write_token)  # type: ignore[attr-defined]
    assert api.get(V + f"/scenes/{place.id}", headers=operator).is_success
    assert api.delete(V + "/me", headers=h).status_code == 202
    assert api.get(V + "/me", headers=h).status_code == 401
    assert {
        "support.visit",
        "support.revoked",
        "key.revoked",
        "person.deleted",
        "account.deleted",
    } <= set(db.scalars(select(AuditEvent.action).where(AuditEvent.account_id == owner)))


def test_transfer_does_not_strand_original_person(api: TestClient, sent: list[str]) -> None:
    a = login(api, "a")
    b = login(api, "b")
    original = profile(api, a)
    issue(api, a, "b", "owner")
    assert accept(api, b, sent[-1]).is_success
    b["X-Organization"] = original["organization"]["id"]
    assert api.delete(V + "/memberships/" + original["id"], headers=b).is_success
    assert profile(api, a)["organization"]["id"] != original["organization"]["id"]
    assert (
        api.get(
            V + "/me", headers=a | {"X-Organization": original["organization"]["id"]}
        ).status_code
        == 404
    )


def test_founder_link_and_replacement(api: TestClient, db: Session) -> None:
    from app.models.account import FOUNDER_ACCOUNT_ID

    a = login(api, "a")
    b = login(api, "b")
    value = {"operatorToken": api.app.state.settings.api_write_token}  # type: ignore[attr-defined]
    for h in (a, b):
        assert api.post(V + "/me/founder", headers=h, json=value).json()["founder"]
        assert api.get(V + "/me", headers=h).json()["founder"]
    assert not api.get(V + "/me", headers=a).json()["founder"]
    assert api.delete(V + "/me", headers=b).status_code == 403
    # The standard database fixture preserves the founder tenant.
    from sqlalchemy import delete

    db.execute(delete(Membership).where(Membership.account_id == FOUNDER_ACCOUNT_ID))
    db.commit()


def test_off_uses_existing_sign_in_without_a_person(api: TestClient, db: Session) -> None:
    from app.services.identity import principal_id

    settings = api.app.state.settings  # type: ignore[attr-defined]
    settings.organizations = False
    subject = uuid4().hex
    caller = login(api, "one", subject=subject)
    identity = principal_id("https://example.com", subject)
    home = db.scalar(select(Account).where(Account.principal_id == identity))
    assert home and home.age_confirmed_at
    assert api.get(V + "/me", headers=caller | {"X-Organization": str(uuid4())}).json()[
        "accountId"
    ] == str(home.id)
    assert not db.scalar(select(Person).where(Person.principal_id == identity))
    assert not db.scalar(select(AuditEvent).where(AuditEvent.account_id == home.id))
    settings.organizations = True
    assert profile(api, caller)["organization"]["id"] == str(home.id)


def test_signup_and_audit_are_atomic(api: TestClient, db: Session) -> None:
    from app.services.identity import principal_id

    subject = uuid4().hex

    def fail(*args: Any) -> None:
        raise RuntimeError("audit unavailable")

    event.listen(AuditEvent, "before_insert", fail)
    try:
        with pytest.raises(RuntimeError, match="audit unavailable"):
            login(api, "atomic", subject=subject)
    finally:
        event.remove(AuditEvent, "before_insert", fail)
    identity = principal_id("https://example.com", subject)
    assert not db.scalar(select(Account).where(Account.principal_id == identity))
    assert not db.scalar(select(Person).where(Person.principal_id == identity))


def test_system_key_lifecycle(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import get_settings
    from app.services import place_keys

    monkeypatch.setattr(get_settings(), "organizations", True)
    place = Scene(name="System")
    db.add(place)
    db.flush()
    row, _ = place_keys.issue(
        db, owner_id=place.owner_id, scene_id=place.id, label="Automation", scopes=["place:read"]
    )
    assert place_keys.revoke(db, scene_id=place.id) == 1
    db.flush()
    assert set(
        db.scalars(
            select(AuditEvent.action).where(
                AuditEvent.target_id == row.id, AuditEvent.actor_kind == "system"
            )
        )
    ) == {"key.issued", "key.revoked"}


def test_each_organization_route_admits_a_signed_in_owner(api: TestClient, db: Session) -> None:
    from fastapi import Request
    from starlette.routing import compile_path

    from app.api import gate
    from app.api.v1.organizations import router
    from tests.test_scan_lockdown import fill

    h = login(api, "member")
    org = UUID(profile(api, h)["organization"]["id"])
    scene = Scene(owner_id=org, name="Room")
    db.add(scene)
    db.commit()
    walked = 0
    for route in router.routes:
        (method,) = route.methods  # type: ignore[attr-defined]
        path = V + route.path  # type: ignore[attr-defined]
        concrete = fill(path, {"scene_id": str(scene.id)})
        match = compile_path(path)[0].fullmatch(concrete)
        assert match
        req = Request(
            {
                "type": "http",
                "app": api.app,
                "method": method,
                "route": route,
                "path": concrete,
                "path_params": match.groupdict(),
                "headers": [(b"authorization", h["Authorization"].encode())],
            }
        )
        gate.gate(req, req.app.state.settings, gate.LazyDb(req))
        assert gate.caller_of(req).customer_route and gate.caller_of(req).owner_id == org
        assert (method, path) in gate.CUSTOMER_ROUTES
        walked += 1
    assert walked == 25


def test_new_route_needs_a_role_entry(api: TestClient) -> None:
    from app.api import gate
    from tests.test_scan_lockdown import routes

    h = login(api, "signed")
    path = V + "/unlisted-customer-action"
    api.app.add_api_route(path, lambda: {"unexpected": True}, methods=["GET"])  # type: ignore[attr-defined]
    assert ("GET", path) not in gate.ROLE_TABLE
    assert api.get(path, headers=h).status_code == 403
    with pytest.raises(AssertionError):
        checked_operations({(m, p): r for m, p, r in routes(api)})


def test_live_token_loses_authority_at_commit(
    api: TestClient, db: Session, sent: list[str]
) -> None:
    a = team(api, login(api, "owner"))
    b = login(api, "second")
    issue(api, a, "second", "admin")
    assert accept(api, b, sent[-1]).is_success
    h = b | {"X-Organization": a["X-Organization"]}
    person = db.get_one(Person, UUID(profile(api, h)["id"]))
    org = db.get_one(Account, UUID(a["X-Organization"]))
    row = db.get_one(Membership, (org.id, person.id))
    assert api.get(V + "/memberships", headers=h).is_success
    row.role = "editor"
    db.commit()
    assert api.get(V + "/memberships", headers=h).status_code == 403
    place = Scene(owner_id=org.id, name="Room")
    db.add(place)
    db.commit()
    path = V + f"/scenes/{place.id}"
    change = {"keepImproving": True}
    assert api.patch(path, headers=h, json=change).is_success
    org.suspended_at = utcnow()
    db.commit()
    assert api.patch(path, headers=h, json=change).status_code == 403
    assert api.get(path, headers=h).is_success
    org.suspended_at = None
    db.delete(row)
    db.commit()
    assert api.get(path, headers=h).status_code == 404
    assert api.get(V + "/people/me", headers=b).is_success
    person.deleted_at = utcnow()
    db.commit()
    assert api.get(V + "/people/me", headers=b).status_code == 401
    assert api.get(path, headers=h).status_code == 401


def test_configured_founder_cannot_revive_removed_membership(api: TestClient, db: Session) -> None:
    from app.models.account import FOUNDER_ACCOUNT_ID

    api.app.state.settings.founder_emails = "founder@example.com"  # type: ignore[attr-defined]
    h = login(api, "founder")
    person_id = UUID(profile(api, h)["id"])
    owner = Membership(
        account_id=FOUNDER_ACCOUNT_ID,
        person_id=UUID(profile(api, login(api, "other"))["id"]),
        role="owner",
    )
    db.add(owner)
    db.delete(db.get_one(Membership, (FOUNDER_ACCOUNT_ID, person_id)))
    db.commit()
    try:
        assert (
            api.get(
                V + "/scenes", headers=h | {"X-Organization": str(FOUNDER_ACCOUNT_ID)}
            ).status_code
            == 404
        )
    finally:
        db.delete(owner)
        db.commit()
