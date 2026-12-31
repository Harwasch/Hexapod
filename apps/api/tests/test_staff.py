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
    assert not settings.staff_login
    assert not any(path.startswith(S) for path in create_app(settings).openapi()["paths"])
    settings.staff_login = True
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
