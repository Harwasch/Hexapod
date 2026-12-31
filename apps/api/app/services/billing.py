"""Organization billing. Only explicit actions, signed deliveries and reconciliation use Stripe."""

import logging
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from sqlalchemy import Select, func, select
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

log = logging.getLogger("twin.billing")
PROVIDER_ERRORS = (
    ProviderError,
    ValueError,
    KeyError,
    TypeError,
    IndexError,
    AttributeError,
    OverflowError,
)
PENDING = ("attempt", "pending_plan", "pending_until", "checkout")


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
        or value.get("status") == "Read only"
    ):
        return []
    return [
        OfferRead(id=key, name=plan.offer.name, price=plan.offer.price)
        for key, plan in s.billing_plans.items()
        if plan.offer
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
            offers=[] if org.deleted_at else offers(s, value),
            portal=bool(s.stripe_secret_key and value.get("customer")),
            invoices=value.get("invoices", []) if s.stripe_secret_key else [],
        )
    )


def open_url(
    db: Session,
    s: Settings,
    org: Account,
    client: Client,
    request: OpenBilling,
    recheck: Callable[[], Account],
) -> str:
    before = rights.state(s, org)
    value = before.copy()
    customer = value.get("customer")
    missing = NotFoundError("billing destination", "")
    if not s.stripe_secret_key or (org.deleted_at and request.type != "portal"):
        raise missing
    if request.type == "checkout":
        if not request.id or request.id not in {o.id for o in offers(s, value)}:
            raise missing
        offer = s.billing_plans[request.id].offer
        assert offer
        if not customer:
            customer = client.customer(org.id)
            value["customer"] = customer
        if (
            value.get("pending_until", 0) > utcnow().timestamp()
            and value.get("pending_plan") != request.id
        ):
            if not value.get("checkout"):
                raise missing
            client.expire(customer, value["checkout"])
            for key in PENDING:
                value.pop(key, None)
        if value.get("pending_until", 0) <= utcnow().timestamp():
            # A completed checkout may still be waiting for its first delivery.
            if value.get("pending_until") and client.snapshot(customer).get("subscription"):
                raise missing
            value.update(attempt=uuid4().hex, pending_plan=request.id)
        url, expires, session = client.checkout(
            customer, offer, value["attempt"], not value.get("subscribed")
        )
        value.update(pending_until=expires, checkout=session)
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
    checked = recheck()
    if rights.state(s, checked) != before or (checked.deleted_at and request.type != "portal"):
        raise ProviderError
    if request.type == "checkout":
        rights.save_state(s, checked, value)
    audit.record(db, org.id, "billing." + request.type, org.id)
    return url


def refreshed(client: Client, current: Data) -> Data:
    value = client.snapshot(current["customer"])
    if value["customer"] != current["customer"]:
        raise ProviderError
    if value.get("unmapped"):
        if "plan" in current:
            value["plan"] = current["plan"]
        log.error("Billing price needs staff review")
    if current.get("status") == "Purchase order" and not value.get("subscription"):
        return {**current, "invoices": value["invoices"]}
    if "subscription" not in value:
        # Invoice deliveries can arrive between checkout creation and payment.
        for key in (*PENDING, "subscribed"):
            if key in current:
                value[key] = current[key]
        if value.get("subscribed"):
            value.setdefault("status", "Cancelled")
    if value.get("status") == "Past due":
        if (
            current.get("status") == "Past due"
            and current.get("subscription") == value.get("subscription")
            and current.get("grace_end")
        ):
            value["grace_end"] = current["grace_end"]
        else:
            value["grace_end"] = int(utcnow().timestamp()) + 7 * 86400
    return value


def receipt_id(s: Settings, event: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"stripe/{s.billing}/{event}")


def _account(s: Settings, customer: str) -> Select[tuple[UUID]]:
    return select(Account.id).where(Account.billing_state[s.billing]["customer"].astext == customer)


def _snapshot(
    db: Session, s: Settings, client: Client, key: UUID, customer: str | None = None
) -> tuple[Account, Data, Data] | None:
    # Hold the billing-only advisory lock from before the read through commit.
    # A concurrent usage sample writes a different part of billing_state.
    org = db.get(Account, key, populate_existing=True)
    if not org:
        return None
    before = rights.state(s, org)
    if not before.get("customer") or (customer and before["customer"] != customer):
        return None
    expected = refreshed(client, before)
    org = db.get_one(Account, key, with_for_update=True, populate_existing=True)
    if rights.state(s, org) != before:
        raise ProviderError
    return org, before, expected


def receipt_row(key: UUID, receipt: UUID) -> AuditEvent:
    return AuditEvent(
        account_id=key, actor_kind="system", action="billing.webhook", target_id=receipt
    )


def _apply(db: Session, s: Settings, client: Client, org: Account, expected: Data) -> None:
    rights.save_state(s, org, expected)
    # A Checkout can settle late, or the portal can reactivate renewal.
    stop = org.deleted_at and expected.get("subscription") and not expected.get("cancel_at")
    if stop:
        queue_renewal(db, org, settings=s)
    db.commit()
    if stop:
        retry_renewals(db, s, client, db.info.pop("renewals", set()))


def receive(db: Session, s: Settings, client: Client, event: str, customer: str) -> None:
    key = db.scalar(_account(s, customer))
    if not key:
        return
    rights.serialize(db, key)
    receipt = receipt_id(s, event)
    if db.scalar(select(AuditEvent.id).filter_by(action="billing.webhook", target_id=receipt)):
        return
    result = _snapshot(db, s, client, key, customer)
    if result is None:
        return
    org, _, expected = result
    db.add(receipt_row(key, receipt))
    _apply(db, s, client, org, expected)


def reconcile(
    db: Session, s: Settings, client: Client, *, apply: bool = False, event: str | None = None
) -> Iterator[UUID]:
    """Compare each organization independently and report failures after the last one."""
    if s.billing == "off":
        return
    query = select(Account.id).where(
        Account.billing_state[s.billing]["customer"].astext.is_not(None)
    )
    recovery = None
    customer = None
    if event is not None:
        receipt = receipt_id(s, event)
        recorded = db.scalar(
            select(AuditEvent.account_id).filter_by(action="billing.webhook", target_id=receipt)
        )
        if recorded:
            query = query.where(Account.id == recorded)
        else:
            customer = client.event_customer(event)
            if not customer:
                return
            query = _account(s, customer)
            recovery = receipt
    failed = False
    for key in list(db.scalars(query)):
        try:
            rights.serialize(db, key)
            result = _snapshot(db, s, client, key, customer)
            if result:
                org, current, expected = result
                if expected != current or recovery:
                    if apply:
                        if recovery and not db.scalar(
                            select(AuditEvent.id).filter_by(
                                action="billing.webhook", target_id=recovery
                            )
                        ):
                            db.add(receipt_row(key, recovery))
                        db.add(
                            AuditEvent(
                                account_id=key,
                                actor_kind="system",
                                action="billing.reconciled",
                                target_id=key,
                            )
                        )
                        _apply(db, s, client, org, expected)
                    else:
                        db.rollback()
                    yield key
                    continue
        except PROVIDER_ERRORS:
            failed = True
            log.error("Billing comparison unavailable for organization %s", key)
        db.rollback()
    if failed:
        raise ProviderError


def queue_renewal(db: Session, org: Account, *, settings: Settings | None = None) -> None:
    """Record the desired stop in the same commit as deletion, including team exits."""
    from app.config import get_settings

    if not org.billing_state:
        return
    s = settings or db.info.get("billing") or get_settings()
    stop = org.deleted_at is not None
    previous = org.billing_state.get("renewal", {})
    mode = previous.get("mode", s.billing)
    if org.billing_state.get("live", {}).get("customer") and mode != "live":
        previous = {}
        if not stop:
            org.billing_state = {k: v for k, v in org.billing_state.items() if k != "renewal"}
            return
        mode = "live"
    account = org.billing_state.get(mode, {})
    if not account.get("customer") or (not stop and not previous):
        return
    intent = dict(
        mode=mode, stop=stop, pending=True, change=uuid4().hex, managed=previous.get("managed")
    )
    org.billing_state = {**org.billing_state, "renewal": intent}
    db.info.setdefault("renewals", set()).add(org.id)
    audit.record(db, org.id, "billing.renewal_requested", org.id)


def _renew(db: Session, s: Settings, client: Client, key: UUID, *, marked: bool = False) -> None:
    rights.serialize(db, key)
    org = db.get_one(Account, key, populate_existing=True)
    intent = org.billing_state.get("renewal")
    if not intent or not intent["pending"]:
        db.rollback()
        return
    if intent["mode"] != s.billing or s.billing == "off":
        raise ProviderError
    before = rights.state(s, org)
    customer = before["customer"]
    stop = intent["stop"]
    managed = intent.get("managed")
    live = refreshed(client, before)
    sub = live.get("subscription")
    if stop and not sub and before.get("pending_until", 0) > utcnow().timestamp():
        if not before.get("checkout"):
            raise ProviderError
        client.expire(customer, before["checkout"])
        for field in PENDING:
            live.pop(field, None)
    if stop and sub and not live.get("cancel_at"):
        if managed != sub:
            # Save the exact subscription before changing it. If acknowledgement
            # is lost, restoration can still distinguish our stop from a prior one.
            db.refresh(org, with_for_update=True)
            if (
                marked
                or org.billing_state.get("renewal") != intent
                or rights.state(s, org) != before
            ):
                raise ProviderError
            org.billing_state = {**org.billing_state, "renewal": dict(intent, managed=sub)}
            db.commit()
            return _renew(db, s, client, key, marked=True)
        client.renewal(customer, sub, True)
        live = refreshed(client, live)
    elif not stop and sub and sub == managed and live.get("cancel_at"):
        client.renewal(customer, sub, False)
        live = refreshed(client, live)
    org = db.get_one(Account, key, with_for_update=True, populate_existing=True)
    updated = org.billing_state.get("renewal")
    if updated != intent or rights.state(s, org) != before:
        raise ProviderError
    rights.save_state(s, org, live)
    state = org.billing_state.copy()
    if stop:
        state["renewal"] = dict(intent, pending=False, managed=managed)
    else:
        state.pop("renewal")
    org.billing_state = state
    db.add(
        AuditEvent(
            account_id=key, actor_kind="system", action="billing.renewal_updated", target_id=key
        )
    )
    db.commit()


def finish_renewal(db: Session, s: Settings, client: Client, key: UUID) -> None:
    """Finish any deletion rollback before handing control to the customer."""
    _renew(db, s, client, key)


def retry_renewals(db: Session, s: Settings, client: Client, keys: set[UUID] | None = None) -> None:
    """One transaction per organization. Failed attempts remain visible to the next sweep."""
    if keys is None:
        keys = set(
            db.scalars(
                select(Account.id).where(
                    Account.billing_state["renewal"]["pending"].as_boolean().is_(True)
                )
            )
        )
    for key in sorted(keys):
        try:
            _renew(db, s, client, key)
        except PROVIDER_ERRORS:
            db.rollback()
            log.error("Billing renewal pending for organization %s", key)


def after_deletion(db: Session) -> None:
    """Called after the deletion transaction commits, never while its locks are held."""
    keys = db.info.pop("renewals", set())
    if not keys:
        return
    from app.config import get_settings
    from app.services.stripe import StripeClient

    s = db.info.get("billing") or get_settings()
    retry_renewals(db, s, db.info.get("billing_client") or StripeClient(s), keys)
