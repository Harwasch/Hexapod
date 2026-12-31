"""Paid invoice adjustments. One durable command per customer at a time."""

import logging
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models.account import Account, AuditEvent
from app.models.base import utcnow
from app.schemas.staff import StaffPayment
from app.services import billing, entitlements, organizations
from app.services.errors import ConflictError
from app.services.stripe import Data, ProviderError, StripeClient

log = logging.getLogger("twin.billing")


class Adjustments:
    def __init__(self, settings: Settings, client: StripeClient) -> None:
        self.settings = settings
        self.client = client

    def invoices(self, org: Account) -> list[tuple[StaffPayment, Data]]:
        customer = entitlements.state(self.settings, org).get("customer")
        if not customer or org.deleted_at or org.billing_state.get("adjustment"):
            return []
        result = []
        totals = org.billing_state.get("adjusted", {})
        for row in self.client.payments(customer):
            currency = row["currency"]
            ref = uuid5(
                NAMESPACE_URL, f"{self.settings.billing}/{org.id}/{customer}/{row['id']}/{currency}"
            )
            paid = row["amount_paid"]
            balance = paid - max(row["post_payment_credit_notes_amount"], totals.get(str(ref), 0))
            if balance <= 0:
                continue
            payment = StaffPayment(
                reference=ref,
                name=row.get("number") or "Invoice",
                currency=currency.upper(),
                decimals=row["decimals"],
                available=balance,
            )
            result.append((payment, row))
        return result

    def choices(self, org: Account) -> list[StaffPayment]:
        try:
            return [payment for payment, _ in self.invoices(org)]
        except billing.PROVIDER_ERRORS:
            log.warning("Payments unavailable")
            return []

    def adjust(
        self, db: Session, account: Account, action: str, amount: int, reference: UUID, staff: UUID
    ) -> None:
        denied = ConflictError("Payment unavailable.")
        try:
            selected = next(
                ((p, row) for p, row in self.invoices(account) if p.reference == reference), None
            )
        except billing.PROVIDER_ERRORS:
            raise denied from None
        if selected is None or action not in ("refund", "credit"):
            raise denied
        payment, row = selected
        if not 0 < amount <= payment.available:
            raise denied
        org = organizations.locked(db, account.id, allow_suspended=True)
        if (
            org.billing_state.get("adjustment")
            or entitlements.state(self.settings, org).get("customer") != row["customer"]
        ):
            raise denied
        totals = org.billing_state.get("adjusted", {}).copy()
        totals[str(reference)] = row["amount_paid"] - payment.available + amount
        job = dict(
            mode=self.settings.billing,
            customer=row["customer"],
            invoice=row["id"],
            currency=row["currency"],
            amount=amount,
            before=row["amount_paid"] - payment.available,
            action=action,
            request=uuid4().hex,
            reference=str(reference),
            at=utcnow().timestamp(),
        )
        org.billing_state = {**org.billing_state, "adjusted": totals, "adjustment": job}


def retry(
    db: Session, settings: Settings, client: StripeClient, account: UUID | None = None
) -> None:
    if not settings.staff_login or settings.billing == "off":
        return
    keys = (
        [account]
        if account
        else list(
            db.scalars(
                select(Account.id).where(
                    Account.billing_state["adjustment"]["mode"].astext == settings.billing
                )
            )
        )
    )
    for key in keys:
        try:
            entitlements.serialize(db, key)
            org = db.get_one(Account, key, populate_existing=True)
            job = org.billing_state.get("adjustment")
            if not job or job["mode"] != settings.billing:
                db.rollback()
                continue
            if job["customer"] != entitlements.state(settings, org).get("customer"):
                raise ProviderError
            stale = utcnow().timestamp() - job["at"] >= 23 * 3600
            if stale and "before" not in job:
                raise ProviderError
            if not stale or not client.adjustment_exists(job):
                client.credit_note(job)
            db.refresh(org, with_for_update=True)
            if org.billing_state.get("adjustment") != job:
                raise ProviderError
            rest = org.billing_state.copy()
            del rest["adjustment"]
            org.billing_state = rest
            db.add(
                AuditEvent(
                    account_id=key,
                    actor_kind="system",
                    action="billing." + job["action"],
                    target_id=UUID(job["reference"]),
                )
            )
            db.commit()
        except billing.PROVIDER_ERRORS:
            db.rollback()
            log.error("Invoice adjustment pending review")
