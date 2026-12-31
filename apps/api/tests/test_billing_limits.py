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
    if mode == "off":
        assert (
            Settings.model_validate(dict(billing=mode, stripe_secret_key=value)).stripe_secret_key
            is None
        )
        return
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
    assert "input_value=" not in str(err.value)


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


def test_off_and_purchase_order(api: TestClient, db: Session, engine: Engine) -> None:
    h = login(api, "solo")
    org = db.get_one(Account, UUID(profile(api, h)["organization"]["id"]))
    before = api.get(V + "/entitlements", headers=h).json()
    from tests.test_query_counts import counting

    disabled = options()
    disabled.billing = "off"
    assert rights.state(disabled, Account(billing_state={"off": {"plan": "team"}})) == {}
    with counting(engine) as checked, pytest.raises(ConflictError):
        rights.purchase_order(db, disabled, org.id, "team", staff=uuid4())
    assert not checked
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
        assert rights.read_only(s, org, now) == (status == "Past due")
        assert (
            rights.status_at(rights.state(s, org), now)
            == {"Trial": "Trial", "Active": "Cancelled", "Past due": "Read only"}[status]
        )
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


def test_off_caps_and_guards() -> None:
    s = options(sso=True)
    s.billing = "off"
    assert rights.limits(s, "team").daily_builds == s.customer_daily_builds
    assert rights.limits(s, "team").storage_bytes is None
    with pytest.raises(ConflictError):
        rights.save_state(s, Account(billing_state={}), {})
    invalid: list[dict[str, object]] = [
        dict(stripe_secret_key="sk_test_" + uuid4().hex),
        dict(billing_return_url="http://example.com"),
        dict(
            billing_plans={
                n: {"offer": {"name": "Plan", "price": "Configured", "priceId": "price_same"}}
                for n in ("a", "b")
            }
        ),
    ]
    for fields in invalid:
        with pytest.raises(ValidationError):
            Settings.model_validate({"billing": "test", "organizations": True, **fields})
    now = utcnow()
    org = Account(billing_state={}, suspended_at=now)
    assert rights.read_only(options(), org)
    org.suspended_at = None
    for status in ("Read only", "Cancelled"):
        org.billing_state = {"test": {"status": status}}
        assert rights.read_only(options(), org) == (status == "Read only")


def test_staff_conflicts(db: Session) -> None:
    org = Account()
    db.add(org)
    db.commit()
    s = options()
    for value in (
        {"subscription": "sub_example"},
        {"pending_until": utcnow().timestamp() + 300},
        {"status": "Cancelled"},
    ):
        if value.get("status"):
            org.deleted_at = utcnow()
        rights.save_state(s, org, value)
        db.commit()
        with pytest.raises(ConflictError):
            rights.purchase_order(db, s, org.id, "team", staff=uuid4())
    org.deleted_at = None
    db.commit()
    rights.purchase_order(db, s, org.id, "team", staff=uuid4())
    db.commit()
    assert rights.state(s, org) == {"status": "Purchase order", "plan": "team"}
    rights.purchase_order(db, s, org.id, None, staff=uuid4())
    assert rights.state(s, org) == {}


def test_redact() -> None:
    from app.observability import Redactor

    key = "sk_test_" + uuid4().hex
    secret = uuid4().hex
    s = options(
        stripe_secret_key=key,
        stripe_webhook_secret=secret,
        billing_return_url="https://example.com",
    )
    redact = Redactor.for_settings(s)
    for sensitive in [key, secret]:
        assert sensitive not in redact(sensitive)
        assert sensitive not in repr(s)


def test_lock_and_erase(db: Session, engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.models.account import Membership, Person
    from app.services import full_delete
    from tests.test_query_counts import counting

    account = Account(kind="team")
    p = Person(principal_id=uuid4().hex)
    db.add_all([account, p])
    db.flush()
    db.add(Membership(account_id=account.id, person_id=p.id, role="owner"))
    db.commit()
    s = options()
    with counting(engine) as queries:
        rights.purchase_order(db, s, account.id, "team", staff=uuid4())
    assert any("FOR UPDATE" in q for q in queries)
    db.rollback()
    db.refresh(account)
    assert not account.billing_state
    rights.save_state(s, account, {"customer": "cus_example"})
    account.deleted_at = utcnow() - timedelta(days=8)
    db.commit()
    from app import config
    from app.services.stripe import ProviderError, StripeClient

    monkeypatch.setattr(config, "get_settings", lambda: s)
    calls = []

    def end(self: StripeClient, customer: str) -> None:
        calls.append(customer)
        if len(calls) == 1:
            raise ProviderError

    monkeypatch.setattr(StripeClient, "erase", end)
    with pytest.raises(ProviderError):
        full_delete.finish_accounts(db)
    db.rollback()
    assert rights.state(s, account)["customer"] == "cus_example"
    assert full_delete.finish_accounts(db) == 1
    assert calls == ["cus_example"] * 2
    assert not account.billing_state
    assert db.scalar(
        select(AuditEvent.id).filter_by(account_id=account.id, action="billing.erased")
    )


def test_erase_guard(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app import config
    from app.services.stripe import ProviderError

    s = options()
    monkeypatch.setattr(config, "get_settings", lambda: s)
    org = Account(billing_state={"test": {"customer": "cus_example"}})
    with pytest.raises(ConflictError):
        rights.erase(db, org)
    org.billing_state = {"live": {"customer": "cus_unavailable"}}
    org.deleted_at = utcnow()
    with pytest.raises(ProviderError):
        rights.erase(db, org)
    assert org.billing_state
    org.billing_state["test"] = {"customer": "cus_example"}
    with pytest.raises(ProviderError):
        rights.erase(db, org)


def test_unique_customer(engine: Engine) -> None:
    from sqlalchemy.exc import IntegrityError

    for mode in ("test", "live"):
        with Session(engine) as db:
            db.add_all(Account(billing_state={mode: {"customer": "cus_same"}}) for _ in range(2))
            with pytest.raises(IntegrityError):
                db.flush()
    with Session(engine) as db:
        key = uuid4()
        db.add_all(
            AuditEvent(
                account_id=uuid4(), actor_kind="system", action="billing.webhook", target_id=key
            )
            for _ in range(2)
        )
        with pytest.raises(IntegrityError):
            db.flush()


def test_off_preserves_live_binding(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app import config
    from app.services.stripe import ProviderError

    monkeypatch.setattr(config, "get_settings", lambda: Settings(_env_file=None))
    org = Account(deleted_at=utcnow(), billing_state={"live": {"customer": "cus_live"}})
    with pytest.raises(ProviderError):
        rights.erase(db, org)
    assert org.billing_state
