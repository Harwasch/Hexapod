"""One live builder per scan (app/services/live_builders.py) and its /scenes/active edge."""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.deps import _db
from app.api.v1 import scenes
from app.main import create_app
from app.models.scene import Scene, Sensor
from app.services import live_builders, live_wake
from app.services.live_builders import SETTLE_S, SHARE_AFTER_S, SILENT_AFTER_S, Builders
from tests.test_live_wake import WRITE, Clock, Fake, headers, settings, waker

A, B, C = (uuid.UUID(int=i) for i in (1, 2, 3))


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def pool(clock: Clock) -> Builders:
    made = Builders(clock)
    clock.now += SETTLE_S
    return made


def test_each_scan_gets_its_own_builder(pool: Builders) -> None:
    assert pool.assign("m1", 2, [], [A, B]).scenes == [A]
    assert pool.assign("m2", 2, [], [A, B]).scenes == [B]
    # Polling again changes nothing.
    assert pool.assign("m1", 2, [A], [A, B]).scenes == [A]
    assert pool.assign("m2", 2, [B], [A, B]).scenes == [B]


def test_builders_share_only_after_another_had_time_to_start(pool: Builders, clock: Clock) -> None:
    pool.assign("m1", 2, [], [A])
    first = pool.assign("m1", 2, [A], [A, B])
    assert first.scenes == [A] and not first.short
    clock.now += 4
    waiting = pool.assign("m1", 2, [A], [A, B])
    assert waiting.scenes == [A] and waiting.short
    clock.now += SHARE_AFTER_S
    assert pool.assign("m1", 2, [A], [A, B]).scenes == [A, B]
    # Never past what the machine allows itself.
    for _ in range(5):
        clock.now += SHARE_AFTER_S
        assert pool.assign("m1", 2, [A, B], [A, B, C]).scenes == [A, B]


def test_a_scan_moves_only_when_its_builder_goes_silent(pool: Builders, clock: Clock) -> None:
    pool.assign("m1", 1, [], [A])
    clock.now += SILENT_AFTER_S - 1
    assert pool.assign("m2", 1, [], [A]).scenes == []
    clock.now += 1
    assert pool.assign("m2", 1, [], [A]).scenes == [A]
    # The first one coming back does not take it again: it winds its copy down.
    assert pool.assign("m1", 1, [A], [A]).scenes == []


def test_a_restarted_builder_gets_its_scan_back(pool: Builders) -> None:
    pool.assign("m1", 1, [], [A])
    pool.assign("m1", 1, [A], [A])
    assert pool.assign("m1", 1, [], [A]).scenes == [A]


def test_an_api_restart_keeps_running_scans_where_they_are(clock: Clock) -> None:
    fresh = Builders(clock)
    # An idle builder polls first and must not be given the scan m1 is still building.
    assert fresh.assign("m2", 1, [], [A]).scenes == []
    assert fresh.assign("m1", 1, [A], [A]).scenes == [A]
    clock.now += SETTLE_S
    assert fresh.assign("m2", 1, [], [A]).scenes == []


def test_an_outage_that_silenced_every_builder_moves_no_scan(pool: Builders, clock: Clock) -> None:
    pool.assign("m1", 1, [], [A])
    clock.now += SILENT_AFTER_S * 4
    pool.demand()
    clock.now += SILENT_AFTER_S
    assert pool.assign("m2", 1, [], [A]).scenes == []
    assert pool.assign("m1", 1, [A], [A]).scenes == [A]


def test_a_paused_scan_returns_to_the_builder_still_holding_it(pool: Builders) -> None:
    pool.assign("m1", 1, [], [A])
    pool.assign("m1", 1, [A], [])
    assert pool.assign("m2", 1, [], [A]).scenes == []
    assert pool.assign("m1", 1, [A], [A]).scenes == [A]
    # Let go, it is anyone's.
    pool.assign("m1", 1, [], [])
    assert pool.assign("m2", 1, [], [A]).scenes == [A]


def test_one_idle_builder_is_kept_warm(pool: Builders) -> None:
    pool.assign("m1", 1, [], [A])
    assert pool.assign("m2", 1, [], [A]).spare
    assert not pool.assign("m3", 1, [], [A]).spare
    assert not pool.assign("m1", 1, [A], [A]).spare


def test_demand_counts_waiting_scans(pool: Builders, clock: Clock) -> None:
    assert pool.demand() == (frozenset(), 1)
    pool.assign("m1", 1, [], [A])
    assert pool.demand() == (frozenset({"m1"}), 1)
    pool.assign("m1", 1, [A], [A, B, C])
    assert pool.demand() == (frozenset({"m1"}), 2)
    clock.now += SHARE_AFTER_S
    pool.assign("m1", 1, [A], [A, B, C])
    assert pool.demand() == (frozenset({"m1"}), 3)
    clock.now += SILENT_AFTER_S
    assert pool.demand()[0] == frozenset()


def machines(**states: str) -> list[dict[str, object]]:
    return [{"id": name, "state": state} for name, state in states.items()]


@pytest.mark.parametrize(
    ("states", "busy", "spares", "answer", "started"),
    [
        ({"m1": "stopped", "m2": "stopped"}, [], 1, "starting", ["m1"]),
        ({"m1": "stopped", "m2": "started"}, [], 1, "up", []),
        ({"m1": "started", "m2": "stopped"}, ["m1"], 1, "starting", ["m2"]),
        ({"m1": "started", "m2": "starting", "m3": "stopped"}, ["m1"], 1, "starting", []),
        ({"m1": "started", "m2": "stopped", "m3": "stopped"}, ["m1"], 2, "starting", ["m2", "m3"]),
        ({"m1": "started", "m2": "started"}, ["m1", "m2"], 1, "up", []),
        ({"m1": "stopping", "m2": "stopped"}, [], 1, "starting", ["m2"]),
    ],
)
def test_a_wake_starts_only_what_is_needed(
    states: dict[str, str], busy: list[str], spares: int, answer: str, started: list[str]
) -> None:
    fake = Fake()
    fake.machines = machines(**states)
    live = waker(fake, Clock())
    live._demand = lambda: (frozenset(busy), spares)
    assert live.wake(settings()).services == answer
    posts = [r.url.path.split("/")[-2] for r in fake.requests if r.method == "POST"]
    assert posts == started


def test_a_builder_taken_by_a_scan_is_replaced_at_once() -> None:
    """The cached answer describes a spare that no longer is one."""
    fake = Fake()
    fake.machines = machines(m1="started", m2="stopped")
    live = waker(fake, Clock())
    demand = (frozenset[str](), 1)
    live._demand = lambda: demand
    assert live.wake(settings()).services == "up"
    demand = (frozenset({"m1"}), 1)
    assert live.wake(settings()).services == "starting"


@pytest.fixture
def client(
    db: Session, pool: Builders, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[TestClient, list[uuid.UUID]]]:
    present: list[tuple[uuid.UUID, uuid.UUID]] = []
    for name in ("one", "two"):
        scene = Scene(id=uuid.uuid4(), name=name)
        db.add(scene)
        db.flush()
        sensor = Sensor(id=uuid.uuid4(), scene_id=scene.id, kind="phone", name=name, simulated=True)
        db.add(sensor)
        db.flush()
        present.append((scene.id, sensor.id))
    monkeypatch.setattr(live_builders, "BUILDERS", pool)
    monkeypatch.setattr(live_wake, "WAKER", waker(Fake(), Clock()))
    app = create_app(settings(api_write_token=WRITE))

    def override_db() -> Iterator[Session]:
        yield db

    async def sensors() -> list[tuple[uuid.UUID, uuid.UUID]]:
        return present

    app.dependency_overrides[_db] = override_db
    app.dependency_overrides[scenes.room_sensors] = sensors
    with TestClient(app) as test_client:
        yield test_client, [scene for scene, _ in present]


def poll(client: TestClient, name: str, held: str = "") -> tuple[list[str], dict[str, str]]:
    response = client.get(
        "/api/v1/scenes/active",
        headers=headers(WRITE)
        | {"X-Live-Builder": name, "X-Live-Builder-Slots": "2", "X-Live-Builder-Scenes": held},
    )
    assert response.status_code == 200, response.text
    return response.json(), dict(response.headers)


def test_builders_are_answered_with_their_own_scans(
    client: tuple[TestClient, list[uuid.UUID]],
) -> None:
    http, ids = client
    first, seen = poll(http, "m1")
    second, _ = poll(http, "m2")
    assert len(first) == len(second) == 1
    assert {*first, *second} == {str(i) for i in ids}
    assert seen["x-live-builder"] == "m1"
    # Everyone else still sees every live scene and takes none.
    everyone = http.get("/api/v1/scenes/active", headers=headers(WRITE))
    assert len(everyone.json()) == 2 and "x-live-builder" not in everyone.headers


def test_only_the_warm_spare_hears_about_wakes(
    client: tuple[TestClient, list[uuid.UUID]],
) -> None:
    http, _ = client
    http.post("/api/v1/live/wake", headers=headers(WRITE))
    for name in ("m1", "m2"):
        assert "x-live-wanted-age" not in poll(http, name)[1]
    assert "x-live-wanted-age" in poll(http, "m3")[1]
    assert "x-live-wanted-age" not in poll(http, "m4")[1]


def test_malformed_builders_and_other_callers_take_nothing(
    client: tuple[TestClient, list[uuid.UUID]], pool: Builders
) -> None:
    http, _ = client
    for bad in (
        {"X-Live-Builder": "m 1"},
        {"X-Live-Builder": "m1", "X-Live-Builder-Slots": "x"},
        {"X-Live-Builder": "m1", "X-Live-Builder-Scenes": "nope"},
    ):
        assert http.get("/api/v1/scenes/active", headers=headers(WRITE) | bad).status_code == 422
    refused = http.get("/api/v1/scenes/active", headers=headers("wrong") | {"X-Live-Builder": "m1"})
    assert refused.status_code == 401
    assert pool.demand() == (frozenset(), 1)
