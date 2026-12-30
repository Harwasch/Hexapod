from collections.abc import Iterator
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.api.deps import _db
from app.config import Settings
from app.main import create_app
from app.models.account import (
    Account,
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


def test_identity_selection_and_deletion(api: TestClient, db: Session) -> None:
    a = login(api, "a")
    p = profile(api, a)
    home = p["organization"]["id"]
    assert p["organization"]["role"] == "owner" and p["email"] == "a@example.com"
    assert db.get_one(Person, UUID(p["id"])).age_confirmed_at
    assert api.patch(V + "/people/me", headers=a, json={"name": "Ada"}).json()["name"] == "Ada"
    t = team(api, a)
    assert profile(api, a)["organization"]["id"] == t["X-Organization"]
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
    assert api.delete(V + "/me", headers=a).status_code == 409
    assert api.get(V + "/memberships", headers=t).json()[0]["id"] == p["id"]
    assert (
        api.get(
            V + "/memberships",
            headers=bearer(api.app.state.settings.api_write_token),  # type: ignore[attr-defined]
        ).status_code
        == 403
    )


def test_entitlements_and_suspension(api: TestClient, db: Session) -> None:
    a = login(api, "a")
    t = team(api, a)
    settings = api.app.state.settings  # type: ignore[attr-defined]
    assert api.get(V + "/entitlements", headers=t).json() == dict(
        plan="default",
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


def test_every_operation_by_role_and_place(
    api: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pathlib import Path

    from fastapi import Request
    from starlette.routing import compile_path

    from app.api import gate
    from app.models.scene import SceneScan
    from app.services.errors import ForbiddenError, NotFoundError
    from tests.test_scan_lockdown import fill, routes

    policy = {}
    for line in Path("tests/organization_routes.txt").read_text().splitlines():
        rank, m, p = line.split()
        policy[m, p] = rank
    operations = {(m, p): route for m, p, route in routes(api)}
    assert operations.keys() == policy.keys()
    assert len(operations) == 489
    settings = api.app.state.settings  # type: ignore[attr-defined]
    settings.customer_daily_builds = 1000
    tenants = [Account() for _ in range(3)]
    db.add_all(tenants)
    db.flush()
    own, _other, shared = [org.id for org in tenants]
    locations = []
    for org in tenants:
        scene = Scene(owner_id=org.id, name="Test")
        db.add(scene)
        db.flush()
        scan = SceneScan(scene_id=scene.id)
        db.add(scan)
        db.flush()
        locations.append((org.id, scene.id, scan.id))
    db.add(
        PlaceShare(
            scene_id=locations[-1][1], account_id=shared, email="share@example.com", role="viewer"
        )
    )
    who = Person(principal_id=uuid4().hex, email="share@example.com")
    db.add(who)
    db.commit()
    ranks = ["viewer", "editor", "admin", "owner"]
    walked = 0
    for role in ranks:

        def identify(*args: object, role: str = role) -> gate.Caller:
            return gate.Caller("customer", own, person_id=who.id, role=role, email=who.email)

        monkeypatch.setattr(gate, "identify", identify)
        for (method, path), route in operations.items():
            minimum = policy[method, path]
            for tenant_id, place, visit in locations:
                walked += 1
                if minimum == "docs":
                    assert api.get(path, follow_redirects=False).status_code in (200, 307)
                    continue
                ids = {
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
                    minimum in ranks and ranks.index(role) >= ranks.index(minimum)
                )
                if tenant_id != own and params.keys() & ids.keys():
                    allowed = (
                        tenant_id == shared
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
                try:
                    gate._judge(req, settings, lambda: db)  # type: ignore[arg-type]
                    actual = True
                except (ForbiddenError, NotFoundError):
                    actual = False
                assert actual == allowed, (method, path, role, tenant_id)
    assert walked == 489 * 4 * 3
