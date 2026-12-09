"""Public, rate-limited reservations and views; private, paginated campaign export."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.api.deps import DbSession, SettingsDep, require_write_token, write_token_scheme
from app.models.offer import OfferReservation, OfferView
from app.schemas.offer import (
    OfferExport,
    OfferReceived,
    OfferReservationCreate,
    OfferReservationRead,
    OfferViewCreate,
    OfferViewRead,
    RefCode,
)

router = APIRouter(prefix="/offers", tags=["offers"])


def require_export_token(
    settings: SettingsDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(write_token_scheme)],
) -> None:
    if not settings.api_write_token:
        raise HTTPException(
            status_code=403, detail="Offer export requires a configured API_WRITE_TOKEN"
        )
    require_write_token(settings, credentials)


@router.post("/views", response_model=OfferReceived, status_code=202)
def record_view(payload: OfferViewCreate, db: DbSession) -> OfferReceived:
    # UUID supplied once per document load; retrying a lost response cannot double-count it.
    db.execute(
        insert(OfferView)
        .values(**payload.model_dump())
        .on_conflict_do_nothing(index_elements=["id"])
    )
    db.commit()
    return OfferReceived()


@router.post("/reservations", response_model=OfferReceived, status_code=202)
def reserve(payload: OfferReservationCreate, db: DbSession) -> OfferReceived:
    if payload.website:
        return OfferReceived()
    db.execute(
        insert(OfferReservation)
        .values(**payload.model_dump(exclude={"website"}))
        .on_conflict_do_nothing(index_elements=["id"])
    )
    db.commit()
    return OfferReceived()


def export_offers(db: Session, ref: str | None, offset: int, limit: int) -> OfferExport:
    reservations = select(OfferReservation)
    views = select(OfferView)
    if ref is not None:
        reservations = reservations.where(OfferReservation.ref == ref)
        views = views.where(OfferView.ref == ref)
    reservation_total = db.scalar(select(func.count()).select_from(reservations.subquery())) or 0
    view_total = db.scalar(select(func.count()).select_from(views.subquery())) or 0
    # Oldest first, so new inserts do not shift pages while an operator exports the next batch.
    reservation_rows = db.scalars(
        reservations.order_by(OfferReservation.created_at, OfferReservation.id)
        .offset(offset)
        .limit(limit)
    ).all()
    view_rows = db.scalars(
        views.order_by(OfferView.created_at, OfferView.id).offset(offset).limit(limit)
    ).all()
    return OfferExport(
        reservations=[OfferReservationRead.model_validate(row) for row in reservation_rows],
        views=[OfferViewRead.model_validate(row) for row in view_rows],
        reservation_total=reservation_total,
        view_total=view_total,
        offset=offset,
        limit=limit,
    )


@router.get("/export", response_model=OfferExport, dependencies=[Depends(require_export_token)])
def export(
    db: DbSession,
    response: Response,
    ref: Annotated[RefCode | None, Query()] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> OfferExport:
    """All refs, or one exact ref. Increase offset until both totals have been exported."""
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Vary"] = "Authorization"
    return export_offers(db, ref, offset, limit)
