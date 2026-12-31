from datetime import timedelta
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.models.base import utcnow
from app.models.privacy import ExpiredPrincipal
from app.services.identity import principal_id
from tests.test_places import rooms as rooms
from tests.test_query_counts import counting
from tests.test_scan_lockdown import ORIGIN, bearer, token
from tests.test_scan_lockdown import locked as locked
from tests.test_team_exit import state


def test_signed_in_cost(locked: TestClient, engine: Engine, db: Session) -> None:
    subject = uuid4().hex
    h = bearer(token(subject, email="former@example.com"))
    assert locked.post("/api/v1/me/age", headers=h, json={"confirmed": True}).is_success
    scope = int(state(locked).settings.tenant_rls)
    for route, count in [("me", 4), ("scenes", 6), ("sites", 3)]:
        with counting(engine) as statements:
            response = locked.get("/api/v1/" + route, headers=h)
        assert response.is_success and len(statements) == count + scope
    db.add(
        ExpiredPrincipal(
            principal_id=principal_id(ORIGIN, subject), until_at=utcnow() + timedelta(hours=1)
        )
    )
    db.commit()
    assert locked.get("/api/v1/me", headers=h).status_code == 401


def test_rollback_absence(locked: TestClient) -> None:
    for method, name in (("GET", "pending"), ("POST", "cancel")):
        absent = locked.request(method, "/api/v1/privacy/absent")
        result = locked.request(method, "/api/v1/privacy/" + name)
        assert result.status_code == absent.status_code == 404
        assert result.content == absent.content


def test_previous_image_path() -> None:
    """The prepared rollback uses the same database installer as a normal release."""
    import tomllib
    from pathlib import Path

    root = Path("../..")
    config = tomllib.loads((root / "fly.toml").read_text())
    assert config["deploy"]["release_command"] == "alembic upgrade head"
    assert all("alembic" not in startup for startup in config["processes"].values())
    guide = (root / "docs/ACCOUNTS_GO_LIVE.md").read_text()
    assert "`codex/accounts-way-back`" in guide and "`alembic upgrade head`" in guide
    assert "--skip-release-command" not in guide
