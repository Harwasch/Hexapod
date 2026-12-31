from collections.abc import Iterator
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, select, text
from sqlalchemy.orm import Session

from app.api.deps import _db
from app.config import Settings
from app.main import create_app
from app.models.account import AuditEvent, Membership, Person, SupportGrant
from app.models.base import utcnow
from app.models.scene import Scene
from app.services import customer_auth
from tests.test_organizations import V, login, profile
from tests.test_scan_lockdown import _Jwks, bearer, token

P = V + "/privacy"


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,
        organizations=True,
        data_export=True,
        recording_version="1",
        provider_version="2",
        api_write_token=uuid4().hex,
        api_warm_start=False,
        customer_auth_base_url="https://example.com",
    )


@pytest.fixture
def rights(
    settings: Settings, engine: Engine, db: Session, monkeypatch: pytest.MonkeyPatch
) -> Iterator[TestClient]:
    from app.models.privacy import Notice

    db.execute(delete(Notice))
    db.execute(delete(Person))
    db.commit()
    app = create_app(settings)
    monkeypatch.setattr(customer_auth, "_jwks", lambda url: _Jwks())

    def sessions() -> Iterator[Session]:
        with Session(engine, expire_on_commit=False) as made:
            yield made

    app.dependency_overrides[_db] = sessions
    with TestClient(app) as client:
        yield client


def fresh(
    api: TestClient, name: str = "one", age: int = 0, verified: bool = True
) -> dict[str, str]:
    h = bearer(
        token(
            str(uuid4()),
            iss="https://example.com",
            aud="https://example.com",
            email=f"{name}@example.com",
            emailVerified=verified,
            auth_time=int(utcnow().timestamp()) - age,
        )
    )
    assert api.post(V + "/me/age", json={"confirmed": True}, headers=h).is_success
    return h


def home(api: TestClient, h: dict[str, str]) -> UUID:
    return UUID(api.get(V + "/me", headers=h).json()["accountId"])


def test_switch(settings: Settings) -> None:
    assert not Settings(_env_file=None).data_export
    for org, enabled in [(True, False), (False, True), (True, True)]:
        settings.organizations, settings.data_export = org, enabled
        paths = create_app(settings).openapi()["paths"]
        assert (P in paths) == (org and enabled)


def test_versions(rights: TestClient, settings: Settings, db: Session) -> None:
    api = rights
    h = login(api, "one")
    assert api.get(P + "/pending", headers=h).json() == {"terms": []}
    settings.legal_live = True
    settings.terms_version = "a"
    settings.privacy_version = "b"
    expected = [{"document": "Terms", "version": "a"}, {"document": "Privacy", "version": "b"}]
    pending = api.get(P + "/pending", headers=h)
    assert "no-store" in pending.headers["cache-control"]
    assert pending.json()["terms"] == [dict(t, path="/" + t["document"].lower()) for t in expected]
    assert api.get(V + "/scenes", headers=h).status_code == 403
    for terms in [[], expected[:1], expected * 2, expected[::-1] + expected[:1]]:
        assert not api.post(
            P + "/agree", json={"surface": "web", "terms": terms}, headers=h
        ).is_success
    assert db.scalar(text("SELECT count(*) FROM consents")) == 0
    assert (
        api.post(P + "/agree", json={"surface": "web", "terms": expected}, headers=h).status_code
        == 204
    )
    assert api.get(V + "/scenes", headers=h).is_success
    assert api.get(P + "/pending", headers=h).json() == {"terms": []}
    settings.terms_version = "c"
    assert len(api.get(P + "/pending", headers=h).json()["terms"]) == 1
    assert (
        api.post(P + "/agree", json={"surface": "web", "terms": expected}, headers=h).status_code
        == 409
    )
    assert api.get(V + "/scenes", headers=h).status_code == 403


def test_consent(rights: TestClient, db: Session, settings: Settings) -> None:
    h = login(rights, "one")
    other = login(rights, "two")
    for headers in [{}, bearer(settings.api_write_token or "")]:
        assert not rights.get(P, headers=headers).is_success
    for route in (
        "/places/phone",
        "/scenes/phone",
        "/places/pairing",
        "/captures/bundles/" + str(uuid4()),
    ):
        r = rights.request("PUT" if "bundles" in route else "POST", V + route, headers=h, json={})
        assert r.status_code == 403 and "Recording" in r.text
    initial = rights.get(P, headers=h).json()
    assert initial["recording"] is False and initial["provider"] == {
        "name": "Anthropic",
        "enabled": False,
    }
    for kind in ["recording", "provider"]:
        assert rights.post(P, headers=h, json={"type": kind, "enabled": True}).status_code == 204
    now = rights.get(P, headers=h).json()
    assert now["provider"]["enabled"] and now["recording"]
    assert rights.get(P, headers=other).json()["recording"] is False
    assert rights.post(V + "/places/phone", headers=h, json={}).status_code != 403
    settings.recording_version = "2"
    assert not rights.get(P, headers=h).json()["recording"]
    assert rights.post(V + "/places/phone", headers=h, json={}).status_code == 403
    for kind in ["provider", "recording"]:
        assert rights.post(P, headers=h, json={"type": kind, "enabled": False}).status_code == 204
    assert not rights.get(P, headers=h).json()["provider"]["enabled"]
    assert db.execute(
        text(
            "SELECT document, version, surface, withdrawn_at IS NOT NULL FROM consents ORDER BY document"
        )
    ).tuples().all() == [("Anthropic", "2", "web", True), ("Recording", "1", "web", True)]
    settings.provider_version = ""
    assert "provider" not in rights.get(P, headers=h).json()
    assert not rights.post(P, headers=h, json={"type": "provider", "enabled": True}).is_success


def test_grants_and_policy(rights: TestClient, db: Session, settings: Settings) -> None:
    api = rights
    h = login(api, "one")
    other = login(api, "two")
    org = home(api, h)
    away = home(api, other)
    a, b, c = [Scene(owner_id=i, name="room") for i in (org, org, away)]
    db.add_all([a, b, c])
    db.commit()

    def grant(scene: Scene | None, hours: int = 24) -> int:
        return api.post(
            P,
            headers=h,
            json={"type": "support", "place": str(scene.id) if scene else None, "hours": hours},
        ).status_code

    assert grant(c) == 404
    assert grant(a, 48) == 422
    assert (
        api.post(
            V + f"/places/{a.id}/support", headers=h, json={"reason": "Help", "hours": 48}
        ).status_code
        == 422
    )
    assert grant(None) == 204
    op = bearer(settings.api_write_token or "")
    for place in (a, b):
        assert api.get(V + f"/scenes/{place.id}", headers=op).is_success
    info = api.get(P, headers=h).json()
    assert info["retention"] is None
    assert (
        len(info["support"]["places"])
        == len(info["support"]["grants"])
        == len(info["support"]["visits"])
        == 2
    )
    for g in db.scalars(select(SupportGrant)):
        assert g.expires_at - g.created_at == timedelta(hours=24)
        revoke = {"type": "revoke", "id": str(g.id)}
        assert api.post(P, headers=other, json=revoke).status_code == 404
        assert api.post(P, headers=h, json=revoke).status_code == 204
        assert api.get(V + f"/scenes/{g.scene_id}", headers=op).status_code == 404
    person = UUID(profile(api, h)["id"])
    member = db.get_one(Membership, (org, person))
    for role in ["viewer", "editor", "admin", "owner"]:
        member.role = role
        db.commit()
        allowed = role in ("owner", "admin")
        assert ("support" in api.get(P, headers=h).json()) == allowed
        assert grant(a, 72) == (204 if allowed else 403)
        for days in [30, 90, 365, None]:
            policy = {"type": "retention", "days": days}
            assert api.post(P, headers=h, json=policy).status_code == (
                204 if role == "owner" else 403
            )
            assert api.get(P, headers=h).json()["retention"] == (days if role == "owner" else None)
    assert api.post(P, headers=h, json={"type": "retention", "days": 1}).status_code == 422
    assert {"support.granted", "support.visit", "support.revoked", "retention.changed"} <= set(
        db.scalars(select(AuditEvent.action).where(AuditEvent.account_id == org))
    )


def test_guest_and_phone(rights: TestClient, settings: Settings, db: Session) -> None:
    settings.guest_scans = True
    for path in ["/guest-scans", "/phone/captures", "/places/phone"]:
        for version in ["", "old"]:
            r = rights.post(
                V + path,
                headers=bearer(settings.api_write_token or "") | {"X-Recording-Consent": version},
                json={},
            )
            assert r.status_code == 403 and "Recording" in r.text
    r = rights.post(V + "/guest-scans", headers={"X-Recording-Consent": "1"}, json={})
    assert r.status_code == 201
    assert (
        str(
            db.scalar(
                text(
                    "SELECT guest_id FROM consents WHERE document='Recording' AND version='1' AND surface='web'"
                )
            )
        )
        == r.json()["placeId"]
    )


def test_provider(rights: TestClient, settings: Settings, db: Session) -> None:
    h = login(rights, "one")
    org = home(rights, h)
    scene = Scene(owner_id=org, name="Room")
    db.add(scene)
    db.commit()
    base = V + f"/scenes/{scene.id}/agent"
    assert rights.get(base + "/options", headers=h).json() == {"options": []}
    assert rights.put(base + "/enabled", headers=h, json={"enabled": True}).status_code == 403
    assert rights.post(P, headers=h, json={"type": "provider", "enabled": True}).status_code == 204
    assert rights.put(base + "/enabled", headers=h, json={"enabled": True}).is_success
    from app.services.consents import permitted

    assert permitted(db, settings, scene.id)
    settings.provider_version = "new"
    assert not permitted(db, settings, scene.id)
    assert rights.post(P, headers=h, json={"type": "provider", "enabled": False}).status_code == 204
    db.refresh(scene)
    assert not scene.agent_enabled and not permitted(db, settings, scene.id)


def test_installed_phone(rights: TestClient, settings: Settings, db: Session) -> None:
    from app.services import phone_key

    key = uuid4().hex
    settings.api_phone_key_hash = phone_key.hash_key(key, salt=uuid4().bytes)
    h = bearer(key)
    path = V + "/phone/captures"
    settings.data_export = False
    assert rights.post(path, json={}, headers=h).status_code == 201
    settings.data_export = True
    assert rights.post(path, json={}, headers=h).status_code == 403
    r = rights.post(path, json={}, headers=h | {"X-Recording-Consent": "1"})
    assert r.status_code == 201
    assert (
        str(db.scalar(text("SELECT guest_capture_id FROM consents WHERE surface='phone'")))
        == r.json()["capture"]["id"]
    )


def test_age_and_scope(rights: TestClient, settings: Settings, db: Session) -> None:
    with pytest.raises(ValueError):
        Settings(_env_file=None, organizations=True, data_export=True, customer_min_age=17)
    h = login(rights, "age")
    person = db.scalars(select(Person)).one()
    person.age_minimum = 16
    db.commit()
    assert rights.get(V + "/scenes", headers=h).status_code == 403
    assert rights.post(V + "/me/age", json={"confirmed": True}, headers=h).is_success
    db.refresh(person)
    assert person.age_minimum == 18
    assert rights.get(P, headers=h | {"X-Organization": str(uuid4())}).status_code == 404
    settings.staff_login = True
    assert (
        rights.post(
            P + "/records",
            headers=bearer(settings.api_write_token or ""),
            json={"email": "test@example.com", "reason": "audit", "action": "find"},
        ).status_code
        == 403
    )


def test_sensor_grant_needs_consent(rights: TestClient, settings: Settings, db: Session) -> None:
    from app.models.scene import Sensor

    scene = Scene(name="Room")
    db.add(scene)
    db.flush()
    sensor = Sensor(scene_id=scene.id, name="browser", kind="browser", simulated=False)
    db.add(sensor)
    db.commit()
    r = rights.post(
        V + f"/scenes/{scene.id}/token",
        headers=bearer(settings.api_write_token or ""),
        json={"role": "sensor", "sensorId": str(sensor.id)},
    )
    assert r.status_code == 403 and "Recording" in r.text


def test_pending_provider_is_inert(rights: TestClient, settings: Settings, db: Session) -> None:
    api = rights
    h = login(api, "operator")
    org = home(api, h)
    place = Scene(owner_id=org, name="Room", agent_enabled=True)
    db.add(place)
    db.commit()
    base = V + f"/scenes/{place.id}/agent"
    assert api.get(base + "/enabled", headers=h).json()["enabled"] is False
    assert api.get(base, headers=h).json()["agentEnabled"] is False
    assert (
        api.post(base + "/runs", headers=h, json={"route": "ours"}).json()["code"]
        == "provider_disabled"
    )
    assert api.post(P, headers=h, json={"type": "provider", "enabled": True}).status_code == 204
    assert api.put(base + "/enabled", headers=h, json={"enabled": True}).is_success
    assert api.get(base + "/enabled", headers=h).json()["enabled"]
    settings.provider_version = "updated"
    assert api.get(base + "/enabled", headers=h).json()["enabled"] is False
    assert api.get(base + "/options", headers=h).json() == {"options": []}


def test_privacy_gate(rights: TestClient, db: Session, settings: Settings) -> None:
    from fastapi import Request
    from starlette.routing import compile_path

    from app.api import gate
    from app.models.account import Account, PlaceShare, ShareSession
    from app.services import place_keys
    from app.services.errors import ForbiddenError, NotFoundError
    from tests.test_scan_lockdown import fill, routes

    operations = [(m, p, r) for m, p, r in routes(rights) if p.startswith(P)]
    assert len(operations) == 7
    auth = login(rights, "member")
    own = home(rights, auth)
    person = UUID(profile(rights, auth)["id"])
    member = db.get_one(Membership, (own, person))
    tenants = [own]
    link = gate.LINK_PREFIX + uuid4().hex
    for share in (None, "viewer", "editor"):
        org = Account()
        db.add(org)
        db.flush()
        tenants.append(org.id)
        place = Scene(owner_id=org.id, name="Garden")
        db.add(place)
        db.flush()
        if share:
            db.add(
                PlaceShare(
                    account_id=org.id,
                    scene_id=place.id,
                    email="member@example.com",
                    person_id=person,
                    role=share,
                )
            )
        if share == "viewer":
            grant = PlaceShare(
                token_hash=place_keys.digest(uuid4().hex),
                account_id=org.id,
                scene_id=place.id,
                role=share,
                expires_at=utcnow() + timedelta(days=1),
            )
            db.add(grant)
            db.flush()
            db.add(ShareSession(session_hash=place_keys.digest(link), share_id=grant.id))
    walked = 0
    for role in ["owner", "admin", "editor", "viewer", "link"]:
        if role != "link":
            member.role = role
        db.commit()
        for tenant in tenants:
            headers = (auth if role != "link" else bearer(link)) | {"X-Organization": str(tenant)}
            for method, path, router in operations:
                concrete = fill(path, {})
                match = compile_path(path)[0].fullmatch(concrete)
                assert match
                req = Request(
                    {
                        "type": "http",
                        "app": rights.app,
                        "route": router,
                        "path": concrete,
                        "method": method,
                        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
                        "path_params": match.groupdict(),
                    }
                )
                try:
                    gate._judge(req, settings, lambda: db)  # type: ignore[arg-type]
                    allowed = True
                except (NotFoundError, ForbiddenError):
                    allowed = False
                assert allowed == (role != "link" and tenant == own and path != P + "/records"), (
                    path,
                    tenant,
                    role,
                )
                walked += 1
    assert walked == 7 * 5 * 4


def test_provider_scope(
    rights: TestClient, db: Session, settings: Settings, storage: object
) -> None:
    from app.api.v1.mcp import TOOLS, Call, ToolRefusedError, call_tool
    from app.services import consents
    from app.services.place_keys import PlaceGrant

    h = login(rights, "first")
    other = login(rights, "second")
    other_id = UUID(profile(rights, other)["id"])
    org = home(rights, h)
    person = db.get_one(Person, UUID(profile(rights, h)["id"]))
    member = db.get_one(Membership, (org, person.id))
    db.add(Membership(person_id=other_id, account_id=org, role="admin"))
    place = Scene(owner_id=org, name="Shared")
    db.add(place)
    db.commit()
    base = V + f"/scenes/{place.id}/agent"
    assert rights.post(P, headers=h, json={"type": "provider", "enabled": True}).is_success
    assert rights.put(base + "/enabled", headers=h, json={"enabled": True}).is_success
    other["X-Organization"] = str(org)
    assert (
        rights.post(base + "/runs", headers=other, json={"route": "ours"}).json().get("code")
        == "provider_disabled"
    )
    assert consents.permitted(db, settings, place.id)
    member.role = "viewer"
    db.flush()
    assert not consents.permitted(db, settings, place.id)
    member.role = "editor"
    person.deleted_at = utcnow()
    db.flush()
    assert not consents.permitted(db, settings, place.id)
    grant = PlaceGrant(uuid4(), org, place.id, (TOOLS["place_summary"].scope,))
    call = Call(db, storage, None, grant, settings)  # type: ignore[arg-type]
    with pytest.raises(ToolRefusedError):
        call_tool(call, "place_summary", {})
