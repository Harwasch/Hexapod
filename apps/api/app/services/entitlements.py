"""Organization limits and mode-specific billing decisions. Reads use local state."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import Settings
from app.models.account import Account, AuditEvent
from app.models.base import utcnow
from app.schemas.organizations import Entitlements
from app.services.errors import ConflictError
from app.services.stripe import Client, StripeClient


def state(settings: Settings, org: Account) -> dict[str, Any]:
    if settings.billing == "off":
        return {}
    return dict(org.billing_state.get(settings.billing, {}))


def save_state(settings: Settings, org: Account, value: dict[str, Any]) -> None:
    if settings.billing == "off":
        raise ConflictError("Billing disabled.")
    org.billing_state = {**org.billing_state, settings.billing: value}


def plan_for(settings: Settings, org: Account) -> str:
    value = state(settings, org)
    if status_at(value, utcnow()) == "Cancelled":
        return "default"
    return str(value.get("plan", org.plan))


def status_at(value: dict[str, Any], now: datetime) -> str:
    status = str(value.get("status", "Active"))
    if value.get("cancel_at") and now.timestamp() >= value["cancel_at"]:
        return "Cancelled"
    if status == "Trial" and now.timestamp() >= (value.get("trial_end") or 0) + 3 * 3600:
        return "Cancelled"
    if status == "Past due" and now.timestamp() >= (value.get("grace_end") or 0):
        return "Read only"
    return status


def read_only(settings: Settings, org: Account, now: datetime | None = None) -> bool:
    return bool(org.suspended_at) or status_at(state(settings, org), now or utcnow()) == "Read only"


def serialize(db: Session, account: UUID) -> None:
    """Order provider operations without blocking membership, builds or uploads."""
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:id, 5))"),
        {"id": "billing/" + str(account)},
    )


def purchase_order(
    db: Session,
    settings: Settings,
    account: UUID,
    plan: str | None,
    *,
    staff: UUID,
    client: Client | None = None,
) -> None:
    """Staff console authorizes the actor. None ends a PO and restores the base plan."""
    if settings.billing == "off" or (plan is not None and plan not in settings.billing_plans):
        raise ConflictError("Plan unavailable.")
    serialize(db, account)
    db.flush()
    org = db.get_one(Account, account, populate_existing=True)
    value = state(settings, org)
    if (
        org.deleted_at
        or value.get("status") == "Read only"
        or value.get("subscription")
        or value.get("pending_until", 0) > utcnow().timestamp()
    ):
        raise ConflictError("Plan unavailable.")
    if value.get("pending_until"):
        customer = value.get("customer")
        if not customer or (client or StripeClient(settings)).snapshot(customer).get(
            "subscription"
        ):
            raise ConflictError("Plan unavailable.")
    org = db.get_one(Account, account, with_for_update=True, populate_existing=True)
    if org.deleted_at or state(settings, org) != value:
        raise ConflictError("Plan changed.")
    if plan is None:
        if value.get("status") != "Purchase order":
            raise ConflictError("No purchase order.")
        value.pop("plan", None)
        value.pop("status", None)
        if value.get("subscribed"):
            value["status"] = "Cancelled"
    else:
        value.update(plan=plan, status="Purchase order")
    save_state(settings, org, value)
    db.add(
        AuditEvent(
            account_id=account,
            actor_kind="staff",
            actor_id=staff,
            action="billing.purchase_order",
            target_id=account,
            detail={"plan": plan or org.plan},
        )
    )


def erase(db: Session, org: Account) -> None:
    """Final purge only. Keep the customer binding until the provider acknowledges it."""
    if org.billing_state:
        from app.config import get_settings
        from app.services.stripe import ProviderError, StripeClient

        settings = db.info.get("billing") or get_settings()
        if settings.billing != "live" and org.billing_state.get("live", {}).get("customer"):
            raise ProviderError
        if customer := state(settings, org).get("customer"):
            if not org.deleted_at:
                raise ConflictError("Organization still active.")
            (db.info.get("billing_client") or StripeClient(settings)).erase(customer)
            before = state(settings, org)
            db.refresh(org, with_for_update=True)
            if not org.deleted_at or state(settings, org) != before:
                raise ProviderError
        org.billing_state = {}
        db.add(
            AuditEvent(
                account_id=org.id, actor_kind="system", action="billing.erased", target_id=org.id
            )
        )


def limits(
    settings: Settings, plan: str = "default", *, company_configured: bool = False
) -> Entitlements:
    overrides = settings.organization_plans.get(plan, {}) if settings.organizations else {}
    configured = settings.billing_plans.get(plan) if settings.billing != "off" else None
    if configured:
        overrides = {
            **overrides,
            **configured.model_dump(by_alias=True, exclude_none=True, exclude={"offer"}),
        }
    return Entitlements(
        plan=plan,
        owned_teams=overrides.get("ownedTeams", settings.customer_owned_teams),
        seats=overrides.get("seats"),
        storage_bytes=overrides.get("storageBytes"),
        daily_builds=overrides.get("dailyBuilds", settings.customer_daily_builds),
        daily_scans=overrides.get("dailyScans", settings.customer_daily_scans),
        places=overrides.get("places", settings.customer_max_places),
        sso=bool(settings.sso and configured and configured.sso)
        if settings.billing != "off"
        else settings.auth_self_hosted and settings.sso and company_configured,
        activity_log=settings.organizations and (not configured or configured.activity_log),
    )


def daily_signups(settings: Settings) -> int:
    """Service-wide sign-up budget."""
    return settings.customer_new_accounts_per_day
