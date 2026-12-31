"""Customer billing and Stripe delivery endpoints."""

from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from app.api.deps import DbSession, SettingsDep
from app.api.gate import lock_member
from app.api.v1.account import SignedIn
from app.schemas.billing import BillingRead, Destination, OpenBilling
from app.services import billing, stripe

router = APIRouter(prefix="/billing", tags=["billing"])
PROVIDER_ERRORS = (
    stripe.ProviderError,
    ValueError,
    KeyError,
    TypeError,
    IndexError,
    AttributeError,
    OverflowError,
)


@router.get("", response_model_exclude_none=True)
def plan(db: DbSession, settings: SettingsDep, caller: SignedIn) -> BillingRead:
    result = billing.describe(db, settings, lock_member(db, caller))
    db.commit()
    return result


@router.post("/open")
def open_billing(
    value: OpenBilling, request: Request, db: DbSession, settings: SettingsDep, caller: SignedIn
) -> Destination:
    org = lock_member(db, caller)
    try:
        url = billing.open_url(db, settings, org, request.app.state.billing_client, value)
    except PROVIDER_ERRORS:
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
        except PROVIDER_ERRORS:
            raise HTTPException(503, "Billing unavailable.") from None
