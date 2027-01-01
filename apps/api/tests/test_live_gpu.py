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


def test_only_one_worker_can_reserve_the_last_call_and_settle_it_once() -> None:
    from datetime import UTC, datetime, timedelta
    from uuid import uuid4

    from app.models.live_gpu import LiveGpuDay

    now = datetime(2026, 12, 22, 12, tzinfo=UTC)
    row = LiveGpuDay(day=now.date(), seconds=50, calls=0)
    a, b = uuid4(), uuid4()
    cap = 50 + live_gpu.CALL_SECONDS
    assert live_gpu.reserve(row, now, cap, a) == "gpu"
    assert row.seconds == cap
    assert live_gpu.reserve(row, now, cap, b) != "gpu"
    live_gpu.settle(row, b, 1)
    assert row.seconds == cap
    live_gpu.settle(row, a, 30)
    live_gpu.settle(row, a, 30)
    assert row.seconds == 80
    assert live_gpu.reserve(row, now, cap, b) == "capped"
    assert live_gpu.reserve(row, now, 7200, b) == "gpu"
    # Others scan at the same moment, up to MAX_CALLS, each debited in full.
    for _ in range(live_gpu.MAX_CALLS - 1):
        assert live_gpu.reserve(row, now, 7200, uuid4()) == "gpu"
    assert row.seconds == 80 + live_gpu.MAX_CALLS * live_gpu.CALL_SECONDS
    # A dead worker leaves its full debit, but cannot pin the accelerator forever.
    assert live_gpu.reserve(row, now, 7200, a) == "busy"
    assert live_gpu.reserve(row, now + timedelta(minutes=5), 7200, a) == "gpu"
    assert row.seconds == 80 + (live_gpu.MAX_CALLS + 1) * live_gpu.CALL_SECONDS


def test_no_gpu_reservation_can_straddle_midnight_or_spend_tomorrow() -> None:
    from datetime import UTC, datetime, timedelta
    from uuid import uuid4

    from app.models.live_gpu import LiveGpuDay

    now = datetime(2026, 12, 22, 23, 59, 59, tzinfo=UTC)
    row = LiveGpuDay(day=now.date(), seconds=0, calls=0)
    assert live_gpu.reserve(row, now, 7200, uuid4()) == "capped"
    assert row.seconds == 0
    tomorrow = now + timedelta(seconds=1)
    fresh = LiveGpuDay(day=tomorrow.date(), seconds=0, calls=0)
    assert live_gpu.reserve(fresh, tomorrow, 0, uuid4()) == "off"
    assert live_gpu.reserve(fresh, tomorrow, 7200, uuid4()) == "gpu"
    live_gpu.settle(fresh, uuid4(), 20)
    assert fresh.seconds == live_gpu.CALL_SECONDS


def test_two_workers_cannot_both_take_the_days_last_call(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from datetime import datetime
    from threading import Barrier
    from uuid import UUID, uuid4

    from app.models.live_gpu import LiveGpuDay

    # Keep the test independent of the final three minutes of a UTC day.
    original = live_gpu.reserve

    def noon(
        row: LiveGpuDay, now: datetime, cap: float, key: UUID, *, background: bool = False
    ) -> live_gpu.GpuState:
        return original(row, now.replace(hour=12), cap, key, background=background)

    monkeypatch.setattr(live_gpu, "reserve", noon)
    config = Settings(live_gpu_daily_seconds=live_gpu.CALL_SECONDS)
    barrier = Barrier(2)
    bind = db.get_bind()

    def request(key: UUID) -> tuple[UUID, str]:
        with Session(bind) as worker:
            barrier.wait(timeout=5)
            return key, live_gpu.charge(worker, config, 0, reserve_id=key).state

    with ThreadPoolExecutor(max_workers=2) as pool:
        answers = dict(pool.map(request, [uuid4(), uuid4()]))
    assert sorted(answers.values()) == ["capped", "gpu"]
    winner = next(key for key, state in answers.items() if state == "gpu")
    assert live_gpu.charge(db, config, 12, settle_id=winner).used_seconds == 12
    assert live_gpu.charge(db, config, 12, settle_id=winner).used_seconds == 12


def test_background_yields_to_scans_and_leaves_the_last_reservation() -> None:
    from datetime import UTC, datetime
    from uuid import uuid4

    from app.models.live_gpu import LiveGpuDay

    now = datetime(2026, 12, 22, 12, tzinfo=UTC)
    row = LiveGpuDay(day=now.date(), seconds=0, calls=0)
    assert live_gpu.reserve(row, now, live_gpu.CALL_SECONDS, uuid4(), background=True) == "capped"
    optional = uuid4()
    assert live_gpu.reserve(row, now, 7200, optional, background=True) == "gpu"
    assert live_gpu.reserve(row, now, 7200, uuid4(), background=True) == "busy"
    # The previous API uses plain UUID keys and parses each ISO expiry.
    assert datetime.fromisoformat(row.reservations[str(optional)]) > now
    legacy = LiveGpuDay(day=row.day, seconds=row.seconds, calls=1, reservations=row.reservations)
    live_gpu.settle(legacy, optional, 12)
    assert legacy.seconds == 12 and legacy.reservations == {}
    for _ in range(live_gpu.MAX_CALLS):
        assert live_gpu.reserve(row, now, 7200, uuid4()) == "gpu"
    assert live_gpu.reserve(row, now, 7200, uuid4()) == "busy"
    assert row.seconds == (live_gpu.MAX_CALLS + 1) * live_gpu.CALL_SECONDS
    live_gpu.settle(row, optional, 12)
    assert row.seconds == live_gpu.MAX_CALLS * live_gpu.CALL_SECONDS + 12
    assert live_gpu.reserve(row, now, 7200, uuid4()) == "busy"
