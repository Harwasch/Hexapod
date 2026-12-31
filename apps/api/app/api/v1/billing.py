"""Customer billing and Stripe delivery endpoints."""

from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from app.api.deps import DbSession, SettingsDep
from app.api.gate import lock_member
from app.api.v1.account import SignedIn
from app.schemas.billing import BillingRead, Destination, OpenBilling
from app.services import billing, entitlements, stripe

router = APIRouter(prefix="/billing", tags=["billing"])


@router.get("", response_model_exclude_none=True)
def plan(db: DbSession, settings: SettingsDep, caller: SignedIn) -> BillingRead:
    result = billing.describe(db, settings, lock_member(db, caller, billing=True))
    db.commit()
    return result


@router.post("/open")
def open_billing(
    value: OpenBilling, request: Request, db: DbSession, settings: SettingsDep, caller: SignedIn
) -> Destination:
    assert caller.owner_id
    entitlements.serialize(db, caller.owner_id)
    org = lock_member(db, caller, for_update=False, billing=True)
    try:
        if value.type == "portal" and org.billing_state.get("renewal", {}).get("pending"):
            billing.finish_renewal(db, settings, request.app.state.billing_client, caller.owner_id)
            entitlements.serialize(db, caller.owner_id)
            org = lock_member(db, caller, for_update=False, billing=True)
            if org.billing_state.get("renewal", {}).get("pending"):
                raise stripe.ProviderError
        url = billing.open_url(
            db,
            settings,
            org,
            request.app.state.billing_client,
            value,
            lambda: lock_member(db, caller, billing=True),
        )
    except billing.PROVIDER_ERRORS:
        raise HTTPException(503, "Billing unavailable.") from None
    db.commit()
    return Destination(url=url)


@router.post("/webhook", status_code=204)
async def webhook(request: Request, db: DbSession, settings: SettingsDep) -> None:
    try:
        event = stripe.verify(
            settings, await request.body(), request.headers.get("stripe-signature", "")
        )
    except stripe.ProviderError:
        raise HTTPException(503, "Billing unavailable.") from None
    except (TypeError, ValueError, KeyError, RecursionError):
        raise HTTPException(400, "Invalid delivery.") from None
    if event:
        try:
            await run_in_threadpool(
                billing.receive, db, settings, request.app.state.billing_client, *event
            )
        except billing.PROVIDER_ERRORS:
            raise HTTPException(503, "Billing unavailable.") from None
