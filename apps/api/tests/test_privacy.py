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
