"""Offer routes against durable SQL tables, with no PostGIS service required.

SQLite is only the isolated test database. Production uses the existing Postgres engine;
the migration is also rehearsed here independently of the earlier PostGIS migrations.
"""

from __future__ import annotations

import importlib
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, func, insert, select
from sqlalchemy.orm import Session

from app.api.deps import _db
from app.api.v1.offers import export_offers, record_view, reserve
from app.config import Settings
from app.main import create_app
from app.models.offer import OfferReservation, OfferView
from app.schemas.offer import OfferReservationCreate, OfferViewCreate

TOKEN = "offers-test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def offer_db(tmp_path: Path) -> Iterator[Session]:
    engine = create_engine(f"sqlite:///{tmp_path / 'offers.sqlite'}")
    OfferView.metadata.tables["offer_views"].create(engine)
    OfferReservation.metadata.tables["offer_reservations"].create(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


@pytest.fixture
def offer_client(offer_db: Session) -> Iterator[TestClient]:
    app = create_app(Settings(_env_file=None, api_write_token=TOKEN, api_phone_key_hash=None))
    app.dependency_overrides[_db] = lambda: offer_db
    # No lifespan needed: these routes neither run workers nor reach any external service.
    yield TestClient(app)


def view(**overrides: object) -> dict[str, object]:
    return {
        "id": str(uuid.uuid4()),
        "offerSlug": "restoration",
        "ref": "eci-josh",
        "priceVersion": "2027-test-01",
        **overrides,
    }


def reservation(**overrides: object) -> dict[str, object]:
    return {
        **view(),
        "name": "A Visitor",
        "email": "visitor@example.com",
        "organisation": "Habitat crew",
        "role": "Restoration contractor",
        "siteLocation": "Marin County",
        "approxAcres": 10,
        "timing": "Spring 2027",
        "notes": "French broom seedlings",
        **overrides,
    }


def test_reservation_and_view_are_durable_attributed_and_idempotent(
    offer_client: TestClient, offer_db: Session
) -> None:
    event = view()
    payload = reservation(viewId=event["id"])
    for _ in range(2):
        assert offer_client.post("/api/v1/offers/views", json=event).status_code == 202
        assert offer_client.post("/api/v1/offers/reservations", json=payload).status_code == 202
    # A fresh SQL session proves this is a committed row, not the route's in-memory state.
    with Session(offer_db.bind) as fresh:
        row = fresh.scalars(select(OfferReservation)).one()
        assert row.ref == "eci-josh"
        assert row.offer_slug == "restoration"
        assert row.view_id == uuid.UUID(str(event["id"]))
        assert row.approx_acres == 10
        assert row.email == "visitor@example.com"
        assert row.price_version == "2027-test-01"
        assert fresh.scalar(select(func.count()).select_from(OfferView)) == 1


def test_zone0_can_reserve_even_if_view_tracking_failed(
    offer_client: TestClient, offer_db: Session
) -> None:
    response = offer_client.post(
        "/api/v1/offers/reservations",
        json=reservation(offerSlug="zone-0", approxAcres=None, homeCity="Berkeley", ref=None),
    )
    assert response.json() == {"status": "received"}
    row = offer_db.scalars(select(OfferReservation)).one()
    assert row.home_city == "Berkeley"
    assert row.ref is None


@pytest.mark.parametrize(
    "changes",
    [
        {"offerSlug": "made-up"},
        {"ref": "person@example.com"},
        {"ref": "x" * 81},
        {"name": " "},
        {"email": "bad@email"},
        {"name": "bad\x00name"},
        {"notes": "bad\x00note"},
        {"approxAcres": -1},
        {"approxAcres": None},
        {"offerSlug": "zone-0", "approxAcres": None},
        {"siteLocation": " "},
        {"notes": "x" * 3001},
        {"extra": "not accepted"},
    ],
)
def test_validation_refuses_bad_input(
    offer_client: TestClient, offer_db: Session, changes: dict[str, object]
) -> None:
    assert (
        offer_client.post("/api/v1/offers/reservations", json=reservation(**changes)).status_code
        == 422
    )
    assert offer_db.scalar(select(func.count()).select_from(OfferReservation)) == 0


def test_honeypot_returns_generic_answer_without_storing(
    offer_client: TestClient, offer_db: Session
) -> None:
    response = offer_client.post("/api/v1/offers/reservations", json=reservation(website="spam"))
    assert response.json() == {"status": "received"}
    assert offer_db.scalar(select(func.count()).select_from(OfferReservation)) == 0


def test_export_is_protected_ref_filtered_and_paginated(offer_client: TestClient) -> None:
    for code in ["eci-josh", "eci-josh", "elsewhere"]:
        assert offer_client.post("/api/v1/offers/views", json=view(ref=code)).status_code == 202
        assert (
            offer_client.post("/api/v1/offers/reservations", json=reservation(ref=code)).status_code
            == 202
        )
    url = "/api/v1/offers/export?ref=eci-josh&limit=1"
    assert offer_client.get(url).status_code == 401
    assert offer_client.get(url, headers={"Authorization": "Bearer wrong"}).status_code == 401
    response = offer_client.get(url, headers=AUTH)
    assert response.headers["Cache-Control"] == "private, no-store"
    first = response.json()
    assert first["reservationTotal"] == first["viewTotal"] == 2
    assert len(first["reservations"]) == len(first["views"]) == 1
    assert first["reservations"][0]["ref"] == "eci-josh"
    second = offer_client.get(url + "&offset=1", headers=AUTH).json()
    assert first["reservations"][0]["id"] != second["reservations"][0]["id"]
    assert offer_client.get(url + "&offset=2", headers=AUTH).json()["views"] == []


def test_export_fails_closed_without_configured_token() -> None:
    app = create_app(Settings(_env_file=None, api_write_token=None, api_phone_key_hash=None))
    assert TestClient(app).get("/api/v1/offers/export").status_code == 403


def test_forms_are_rate_limited_before_parsing_and_views_have_separate_budget(
    offer_client: TestClient,
) -> None:
    for _ in range(3):
        assert offer_client.post("/api/v1/offers/reservations", json={}).status_code == 422
    limited = offer_client.post("/api/v1/offers/reservations", json=reservation())
    assert limited.status_code == 429
    assert int(limited.headers["Retry-After"]) > 0
    assert offer_client.post("/api/v1/offers/views", json=view()).status_code == 202


def test_views_are_also_bounded(offer_client: TestClient) -> None:
    for _ in range(20):
        assert offer_client.post("/api/v1/offers/views", json={}).status_code == 422
    assert offer_client.post("/api/v1/offers/views", json=view()).status_code == 429


def test_body_size_limit(offer_client: TestClient) -> None:
    response = offer_client.post("/api/v1/offers/reservations", content="x" * 25_000)
    assert response.status_code == 413


def test_migration_upgrade_and_downgrade(tmp_path: Path) -> None:
    spec = importlib.util.spec_from_file_location(
        "offers_migration", "alembic/versions/0041_offers.py"
    )
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = create_engine(f"sqlite:///{tmp_path / 'migration.sqlite'}")
    with engine.begin() as connection:
        context = MigrationContext.configure(connection)
        with Operations.context(context):
            migration.upgrade()
            connection.execute(
                insert(OfferView).values(
                    id=uuid.uuid4(), offer_slug="offers", ref="test", price_version="2027-test-01"
                )
            )
            assert connection.scalar(select(func.count()).select_from(OfferView)) == 1
            migration.downgrade()
    engine.dispose()


def test_sql_roundtrip_without_http(offer_db: Session) -> None:
    """Also runnable where sandbox IPC prevents the TestClient's thread portal."""
    event = OfferViewCreate.model_validate(view())
    payload = OfferReservationCreate.model_validate(reservation(viewId=str(event.id)))
    for _ in range(2):
        record_view(event, offer_db)
        reserve(payload, offer_db)
    report = export_offers(offer_db, "eci-josh", 0, 1)
    assert report.view_total == report.reservation_total == 1
    assert report.reservations[0].view_id == report.views[0].id
    assert report.reservations[0].email == "visitor@example.com"
    assert report.reservations[0].approx_acres == 10
    assert report.views[0].price_version == "2027-test-01"
    assert export_offers(offer_db, "elsewhere", 0, 500).reservations == []
    assert export_offers(offer_db, "eci-josh", 1, 1).views == []
    with Session(offer_db.bind) as fresh:
        assert fresh.scalar(select(func.count()).select_from(OfferReservation)) == 1


def test_sql_zone0_and_honeypot_without_http(offer_db: Session) -> None:
    payload = reservation(offerSlug="zone-0", approxAcres=None, homeCity="Mill Valley", ref=None)
    reserve(OfferReservationCreate.model_validate({**payload, "website": "spam"}), offer_db)
    assert export_offers(offer_db, None, 0, 10).reservation_total == 0
    reserve(OfferReservationCreate.model_validate(payload), offer_db)
    report = export_offers(offer_db, None, 0, 10)
    assert report.reservation_total == 1
    assert report.reservations[0].home_city == "Mill Valley"
    assert report.reservations[0].ref is None


@pytest.mark.parametrize(
    "changes",
    [
        {"name": " "},
        {"email": "not-mail"},
        {"ref": "email@example.com"},
        {"ref": "x" * 81},
        {"offerSlug": "offers"},
        {"approxAcres": float("nan")},
        {"approxAcres": 0},
        {"approxAcres": None},
        {"homeCity": "invalid-for-restoration"},
        {"offerSlug": "zone-0", "approxAcres": None},
        {"notes": "bad\x00"},
    ],
)
def test_schema_validation_without_http(changes: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        OfferReservationCreate.model_validate(reservation(**changes))
