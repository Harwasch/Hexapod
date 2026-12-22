"""The live-preview GPU's daily budget (app/services/live_gpu.py, POST /live/gpu)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.deps import _db
from app.config import Settings
from app.main import create_app
from app.services import live_gpu

WRITE = "the-write-token-for-gpu"


def test_budget_accumulates_per_day_and_caps(db: Session) -> None:
    config = Settings(live_gpu_daily_seconds=100)
    day = date(2026, 12, 22)
    assert live_gpu.charge(db, config, 0, day=day).state == "gpu"
    assert live_gpu.charge(db, config, 60, 1, day=day).used_seconds == 60
    # Under the budget: one more call may start, even if it then overshoots.
    assert live_gpu.charge(db, config, 39.5, 1, day=day).state == "gpu"
    capped = live_gpu.charge(db, config, 30, 1, day=day)
    assert (capped.state, capped.used_seconds) == ("capped", 129.5)
    assert live_gpu.charge(db, config, 0, day=day).state == "capped"
    # A new UTC day starts empty.
    assert live_gpu.charge(db, config, 0, day=date(2026, 12, 23)).used_seconds == 0


def test_a_zero_budget_is_off(db: Session) -> None:
    assert live_gpu.charge(db, Settings(live_gpu_daily_seconds=0), 0).state == "off"


def test_default_budget_is_two_gpu_hours() -> None:
    assert Settings(_env_file=None).live_gpu_daily_seconds == 7200


@pytest.fixture
def client(db: Session) -> Iterator[TestClient]:
    app = create_app(Settings(api_write_token=WRITE, live_gpu_daily_seconds=50))

    def override_db() -> Iterator[Session]:
        yield db

    app.dependency_overrides[_db] = override_db
    with TestClient(app) as test_client:
        yield test_client


def test_route_charges_and_reports(client: TestClient) -> None:
    auth = {"Authorization": f"Bearer {WRITE}"}
    first = client.post("/api/v1/live/gpu", headers=auth, json={"seconds": 20, "calls": 1})
    assert first.status_code == 200
    assert first.json()["state"] == "gpu" and first.json()["usedSeconds"] == 20
    second = client.post("/api/v1/live/gpu", headers=auth, json={"seconds": 40})
    assert second.json() | {"day": None} == {
        "day": None,
        "usedSeconds": 60,
        "budgetSeconds": 50,
        "state": "capped",
    }


def test_route_needs_the_write_token_and_a_sane_charge(client: TestClient) -> None:
    assert client.post("/api/v1/live/gpu", json={}).status_code == 401
    auth = {"Authorization": f"Bearer {WRITE}"}
    for bad in ({"seconds": -1}, {"seconds": 1e6}, {"calls": -1}):
        assert client.post("/api/v1/live/gpu", headers=auth, json=bad).status_code == 422
