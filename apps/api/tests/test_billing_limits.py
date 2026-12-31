"""The same organization can move between rollouts without changing its legacy plan."""

import json
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from app.config import Settings
from app.models.account import Account, AuditEvent
from app.models.base import utcnow
from app.services import entitlements as rights
from app.services.errors import ConflictError
from tests.test_organizations import V, login, profile
from tests.test_organizations import api as api
from tests.test_place_migration import load

PLANS = {
    "team": {
        "seats": 2,
        "storageBytes": 10,
        "dailyBuilds": 1,
        "dailyScans": 4,
        "places": 5,
        "sso": True,
        "activityLog": False,
    }
}


def options(**kwargs: object) -> Settings:
    return Settings.model_validate(
        dict(organizations=True, billing="test", billing_plans=PLANS, **kwargs)
    )


@pytest.mark.parametrize(
    "mode,live,key",
    [
        ("off", False, "live"),
        ("live", False, "live"),
        ("test", True, "live"),
        ("live", True, "test"),
        ("test", False, "unknown"),
    ],
)
def test_mixed_modes(mode: str, live: bool, key: str) -> None:
    value = f"sk_{key}_{uuid4().hex}"
    with pytest.raises(ValidationError) as err:
        Settings.model_validate(
            dict(
                organizations=True,
                billing=mode,
                billing_live=live,
                stripe_secret_key=value,
                stripe_webhook_secret=uuid4().hex,
                billing_return_url="https://example.com",
            )
        )
    assert value not in str(err.value)


def test_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BILLING_PLANS", json.dumps(PLANS))
    assert Settings(_env_file=None).billing == "off"
    with pytest.raises(ValidationError):
        Settings(_env_file=None, billing="test")
    for mode in ("test", "live"):
        s = Settings.model_validate(
            dict(
                organizations=True,
                billing=mode,
                billing_live=mode == "live",
                stripe_secret_key=f"sk_{mode}_{uuid4().hex}",
                stripe_webhook_secret=uuid4().hex,
                billing_return_url="https://example.com",
            )
        )
        assert s.billing_plans["team"].daily_builds == 1
    with pytest.raises(ValidationError):
        Settings.model_validate(dict(billing_plans={"bad": {"seats": -1}}))


def test_off_and_purchase_order(api: TestClient, db: Session) -> None:
    h = login(api, "solo")
    org = db.get_one(Account, UUID(profile(api, h)["organization"]["id"]))
    before = api.get(V + "/entitlements", headers=h).json()
    s = options(sso=True)
    staff = uuid4()
    rights.purchase_order(db, s, org.id, "team", staff=staff)
    db.commit()
    assert org.plan == "default"
    assert api.get(V + "/entitlements", headers=h).json() == before
    assert rights.plan_for(s.model_copy(update={"billing": "live"}), org) == "default"
    assert rights.plan_for(s, org) == "team"
    assert db.scalar(
        select(AuditEvent).filter_by(
            account_id=org.id, actor_kind="staff", actor_id=staff, action="billing.purchase_order"
        )
    )
    enabled = api.app.state.settings  # type: ignore[attr-defined]
    enabled.billing_plans = s.billing_plans
    enabled.billing = "test"
    assert not api.get(V + "/entitlements", headers=h).json()["sso"]
    enabled.sso = True
    assert api.get(V + "/entitlements", headers=h).json() == dict(
        PLANS["team"], plan="team", ownedTeams=3
    )
    assert api.get(V + "/activity", headers=h).status_code == 403
    assert api.get(V + "/activity.csv", headers=h).status_code == 403
    for config, plan in [(Settings(_env_file=None), "team"), (s, "missing")]:
        with pytest.raises(ConflictError):
            rights.purchase_order(db, config, org.id, plan, staff=staff)
    rights.erase(db, org)
    assert not org.billing_state


def test_state_deadlines() -> None:
    now = utcnow()
    org = Account(plan="default", billing_state={})
    s = options()
    for status, field in [
        ("Past due", "grace_end"),
        ("Trial", "trial_end"),
        ("Active", "cancel_at"),
    ]:
        org.billing_state = {
            "test": {"status": status, field: int(now.timestamp()), "plan": "team"}
        }
        assert not rights.read_only(s, org, now - timedelta(seconds=1))
        assert rights.read_only(s, org, now)
        assert not rights.read_only(Settings(_env_file=None), org, now)
    org.suspended_at = now
    assert rights.read_only(s, org, now)


def test_additive_billing(engine: Engine) -> None:
    migration = load("alembic/versions/0080_billing.py")
    with engine.connect() as db, Operations.context(MigrationContext.configure(db)):
        migration.downgrade()
        old = "INSERT INTO accounts(id,name,created_at,plan) VALUES (gen_random_uuid(),'Home',now(),'old') RETURNING id"
        tenant = db.scalar(text(old))
        migration.upgrade()
        for key in (tenant, db.scalar(text(old))):
            assert db.execute(
                text("SELECT plan,billing_state FROM accounts WHERE id=:id"), {"id": key}
            ).one() == ("old", {})
