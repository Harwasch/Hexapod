"""Organization lifecycle and request budgets exercised against the real API."""

from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.account import (
    FOUNDER_ACCOUNT_ID,
    Membership,
)
from tests.test_organizations import Headers, V, login, profile
from tests.test_organizations import api as api
from tests.test_organizations import sent as sent
from tests.test_scan_lockdown import bearer, token


def signed(name: str, subject: str | None = None, **claims: Any) -> Headers:
    return bearer(
        token(
            subject or uuid4().hex,
            email=f"{name}@example.com",
            iss="https://example.com",
            aud="https://example.com",
            **claims,
        )
    )


def test_legacy_founder_sync(api: TestClient, db: Session) -> None:
    settings = api.app.state.settings  # type: ignore[attr-defined]
    old = login(api, "old")
    new = login(api, "new")
    payload = {"operatorToken": settings.api_write_token}
    assert api.post(V + "/me/founder", headers=old, json=payload).is_success
    settings.organizations = False
    assert api.post(V + "/me/founder", headers=new, json=payload).is_success
    settings.organizations = True
    assert (
        api.get(V + "/me", headers=old | {"X-Organization": str(FOUNDER_ACCOUNT_ID)}).status_code
        == 404
    )
    assert api.get(V + "/me", headers=new).json()["founder"]
    assert not api.get(V + "/me", headers=old).json()["founder"]
    assert (
        len(list(db.scalars(select(Membership).where(Membership.account_id == FOUNDER_ACCOUNT_ID))))
        == 1
    )


def test_config_and_age_reconcile(api: TestClient, db: Session) -> None:
    settings = api.app.state.settings  # type: ignore[attr-defined]
    f = login(api, "configured")
    h = signed("age")
    assert api.get(V + "/me", headers=h).is_success
    settings.organizations = False
    assert api.post(V + "/me/age", headers=h, json={"confirmed": True}).is_success
    settings.founder_emails = "configured@example.com"
    settings.organizations = True
    assert api.get(V + "/me", headers=f).json()["founder"]
    assert api.get(V + "/me", headers=h).json()["ageConfirmed"]
    settings.organizations = False
    assert api.delete(V + "/me", headers=h).is_success
    settings.organizations = True
    assert api.get(V + "/me", headers=h).status_code == 401


def test_sync_preflight(api: TestClient, db: Session) -> None:
    from app.services import organizations

    settings = api.app.state.settings  # type: ignore[attr-defined]
    settings.organizations = False
    h = login(api, "legacy")
    home = UUID(api.get(V + "/me", headers=h).json()["accountId"])
    settings.organizations = True
    with pytest.raises(RuntimeError, match="sync"):
        organizations.check_sync(db, settings)
    assert organizations.sync(db, settings, write=False) > 0
    assert not db.scalar(select(Membership).where(Membership.account_id == home))
    assert organizations.sync(db, settings, write=True) > 0
    db.commit()
    assert organizations.sync(db, settings, write=True) == 0
    organizations.check_sync(db, settings)
    assert profile(api, h)["organization"]["id"] == str(home)
