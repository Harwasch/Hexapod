"""Organization billing. Only explicit actions, signed deliveries and reconciliation use Stripe."""

from collections.abc import Iterator
from datetime import UTC, datetime
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models.account import Account, AuditEvent, Membership, UsageEvent
from app.models.base import utcnow
from app.models.scene import Scene
from app.schemas.billing import BillingRead, OfferRead, OpenBilling, Usage
from app.services import audit, usage
from app.services import entitlements as rights
from app.services.errors import NotFoundError
from app.services.stripe import Client, Data, ProviderError


def metered(db: Session, org: Account, now: datetime) -> Usage:
    """At most one sample per minute on the Plan screen. Never used for admission."""
    sample = org.billing_state.get("usage")
    if sample and now.timestamp() < sample["until"]:
        return Usage.model_validate(sample["values"])
    events = select(
        func.count().filter(UsageEvent.kind == "build"),
        func.count().filter(UsageEvent.kind == "scan"),
    ).where(UsageEvent.owner_id == org.id, UsageEvent.at > now - usage.DAY)
    builds, scans = db.execute(events).one()
    values = Usage(
        storage_bytes=usage.stored_bytes(db, org.id),
        daily_builds=builds,
        daily_scans=scans,
        seats=db.scalar(select(func.count()).where(Membership.account_id == org.id)) or 0,
        places=db.scalar(
            select(func.count()).where(Scene.owner_id == org.id, Scene.deleted_at.is_(None))
        )
        or 0,
    )
    org.billing_state = {
        **org.billing_state,
        "usage": {"until": now.timestamp() + 60, "values": values.model_dump()},
    }
    return values


def offers(s: Settings, value: Data) -> list[OfferRead]:
    if (
        not s.stripe_secret_key
        or value.get("subscription")
        or value.get("status") == "Purchase order"
    ):
        return []
    return [
        OfferRead(id=key, name=plan.offer.name, price=plan.offer.price)
        for key, plan in s.billing_plans.items()
        if plan.offer
        and (
            value.get("pending_until", 0) <= utcnow().timestamp()
            or value.get("pending_plan") == key
        )
    ]


def describe(db: Session, s: Settings, org: Account) -> BillingRead:
    now = utcnow()
    value = rights.state(s, org)
    counts = metered(db, org, now)
    caps = rights.limits(s, rights.plan_for(s, org)).model_dump(by_alias=True)
    warnings = [
        k
        for k, v in counts.model_dump(by_alias=True).items()
        if caps[k] is not None and 5 * v >= 4 * caps[k]
    ]

    def date(key: str) -> datetime | None:
        return datetime.fromtimestamp(value[key], UTC) if value.get(key) else None

    return BillingRead.model_validate(
        dict(
            status=rights.status_at(value, now),
            trial_ends=date("trial_end"),
            grace_ends=date("grace_end"),
            cancel_at=date("cancel_at"),
            usage=counts,
            warnings=warnings,
            offers=offers(s, value),
            portal=bool(s.stripe_secret_key and value.get("customer")),
            invoices=value.get("invoices", []) if s.stripe_secret_key else [],
        )
    )


def open_url(db: Session, s: Settings, org: Account, client: Client, request: OpenBilling) -> str:
    value = rights.state(s, org)
    customer = value.get("customer")
    missing = NotFoundError("billing destination", "")
    if not s.stripe_secret_key:
        raise missing
    if request.type == "checkout":
        if not request.id or request.id not in {o.id for o in offers(s, value)}:
            raise missing
        offer = s.billing_plans[request.id].offer
        assert offer
        if not customer:
            customer = client.customer(org.id)
            value["customer"] = customer
        if value.get("pending_until", 0) <= utcnow().timestamp():
            # A completed checkout may still be waiting for its first delivery.
            if value.get("pending_until") and client.snapshot(customer).get("subscription"):
                raise missing
            value.update(attempt=uuid4().hex, pending_plan=request.id)
        url, expires = client.checkout(
            customer, offer, value["attempt"], not value.get("subscribed")
        )
        value["pending_until"] = expires
        rights.save_state(s, org, value)
    elif customer and request.type == "portal" and request.id is None:
        url = client.portal(customer)
    elif (
        customer
        and request.type == "invoice"
        and request.id
        and request.id in {i["id"] for i in value.get("invoices", [])}
    ):
        url = client.invoice(customer, request.id)
    else:
        raise missing
    audit.record(db, org.id, "billing." + request.type, org.id)
    return url


def refreshed(client: Client, current: Data) -> Data:
    value = client.snapshot(current["customer"])
    if value["customer"] != current["customer"]:
        raise ProviderError
    if current.get("status") == "Purchase order":
        return {**current, "invoices": value["invoices"]}
    if "subscription" not in value:
        # Invoice deliveries can arrive between checkout creation and payment.
        for key in ("attempt", "pending_plan", "pending_until", "subscribed"):
            if key in current:
                value[key] = current[key]
    elif (
        value.get("subscription") == current.get("subscription")
        and "grace_end" in value
        and "grace_end" in current
    ):
        value["grace_end"] = min(value["grace_end"], current["grace_end"])
    return value


def receipt_id(s: Settings, event: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"stripe/{s.billing}/{event}")


def receive(db: Session, s: Settings, client: Client, event: str, customer: str) -> None:
    # One current snapshot per new event, fetched *after* the lock. Rollback loses
    # both the receipt and the update so a provider retry can finish the work.
    org = db.scalar(
        select(Account)
        .where(Account.billing_state[s.billing]["customer"].astext == customer)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not org:
        return
    receipt = receipt_id(s, event)
    if db.scalar(select(AuditEvent.id).filter_by(action="billing.webhook", target_id=receipt)):
        return
    rights.save_state(s, org, refreshed(client, rights.state(s, org)))
    db.add(
        AuditEvent(
            account_id=org.id, actor_kind="system", action="billing.webhook", target_id=receipt
        )
    )
    db.commit()


def reconcile(
    db: Session, s: Settings, client: Client, *, apply: bool = False, event: str | None = None
) -> Iterator[UUID]:
    """Compare one locked account at a time. Report only local IDs, never payloads."""
    if s.billing == "off":
        return
    query = select(Account.id).where(
        Account.billing_state[s.billing]["customer"].astext.is_not(None)
    )
    if event is not None:
        query = query.where(
            Account.id
            == select(AuditEvent.account_id)
            .filter_by(action="billing.webhook", target_id=receipt_id(s, event))
            .scalar_subquery()
        )
    keys = list(db.scalars(query))
    for key in keys:
        org = db.get(Account, key, with_for_update=True, populate_existing=True)
        if org and (current := rights.state(s, org)).get("customer"):
            expected = refreshed(client, current)
            if expected != current:
                if apply:
                    rights.save_state(s, org, expected)
                    db.add(
                        AuditEvent(
                            account_id=org.id,
                            actor_kind="system",
                            action="billing.reconciled",
                            target_id=key,
                        )
                    )
                    db.commit()
                else:
                    db.rollback()
                yield key
                continue
        db.rollback()
