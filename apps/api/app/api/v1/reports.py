"""Problems with a place, reported from the web app's /report page (launch legal pack, item 6).

`POST` is open to anyone, signed in or not: a shared place is seen by people with no account.
It is bounded the way scan requests are: a per-client rate limit and a body cap before the
body is read (app/main.py), a cap on the day's reports across every client, a honeypot field,
and one generic answer, which never says whether the place exists. `GET` holds emails, so it
always takes the write token: the admin console reads it.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from app.api.deps import DbSession, SettingsDep
from app.api.v1.scan_requests import DAILY_CAP_RETRY_S, require_list_token
from app.schemas.report import ReportCreate, ReportRead, ReportReceived
from app.services import reports

router = APIRouter(prefix="/reports", tags=["reports"])


@router.post(
    "",
    response_model=ReportReceived,
    status_code=202,
    responses={
        413: {"description": "The request body is larger than this route accepts"},
        429: {"description": "Too many reports from this client; see Retry-After"},
        503: {"description": "The day's reports are all in; see Retry-After"},
    },
)
def create(payload: ReportCreate, db: DbSession, settings: SettingsDep) -> ReportReceived:
    """Report a problem with a place. No token. Answered `received` whether stored or not."""
    try:
        reports.create_report(db, payload, daily_cap=settings.reports_daily_cap)
    except reports.DailyCapReached as capped:
        raise HTTPException(
            status_code=503,
            detail="We cannot take more reports right now. Please try again later.",
            headers={"Retry-After": str(DAILY_CAP_RETRY_S)},
        ) from capped
    return ReportReceived()


@router.get(
    "",
    response_model=list[ReportRead],
    dependencies=[Depends(require_list_token)],
    responses={403: {"description": "No write token is configured on this server"}},
)
def list_reports(
    db: DbSession,
    response: Response,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> list[ReportRead]:
    """The most recent reports first. Write token required: they hold contact details."""
    response.headers["Cache-Control"] = "private, no-store"
    return [ReportRead.model_validate(r) for r in reports.list_reports(db, limit)]
