"""Pre-waking the live room and scene services (app/services/live_wake.py, POST /live/wake).

Fly's Machines API and the room's signaling origin are an `httpx.MockTransport`: what is
asserted is which calls are made, how often, and that no credential reaches a log.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.deps import _db
from app.api.v1 import places, scenes
from app.config import Settings
from app.main import create_app
from app.schemas.scene import GrantRequest
from app.services import live_wake, phone_key
from app.services.live_wake import FRESH_S, PENDING_S, LiveState, LiveWaker, room_origin
from app.services.ratelimit import LIVE_WAKE, RateLimits

SERVICES = "hex-scene-services"
TOKEN = "FlyV1 fm2_livewakesecret0123456789"
WRITE = "the-write-token-for-wake"
KEY = "abcd-efgh-jkmn"


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


ROOM = "hex-scene-room"
ROOM_TOKEN = "FlyV1 fm2_roomwakesecret0123456789"


class Fake:
    """The room's origin and the services and room apps' machines."""

    def __init__(self, state: str = "stopped", room: int | None = 200) -> None:
        self.machines: list[dict[str, Any]] = [{"id": "m1", "state": state}]
        self.room_machines: list[dict[str, Any]] = [{"id": "r1", "state": "stopped"}]
        self.room = room
        self.requests: list[httpx.Request] = []
        self.list_status = 200

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.host == "room.example":
            if self.room is None:
                raise httpx.ConnectTimeout("timed out", request=request)
            return httpx.Response(self.room, text="OK")
        if f"/apps/{ROOM}/" in request.url.path:
            assert request.headers["Authorization"] == ROOM_TOKEN
            if request.method == "GET":
                return httpx.Response(self.list_status, json=self.room_machines)
            self.room_machines[0]["state"] = "starting"
            return httpx.Response(200, json={})
        assert request.headers["Authorization"] == TOKEN
        if request.method == "GET" and request.url.path == f"/v1/apps/{SERVICES}/machines":
            if self.list_status != 200:
                return httpx.Response(self.list_status, text=TOKEN)
            return httpx.Response(200, json=self.machines)
        if request.method == "POST" and request.url.path.endswith("/start"):
            self.machines[0]["state"] = "starting"
            return httpx.Response(200, json={})
        return httpx.Response(404)

    def calls(self, kind: str) -> int:
        if kind == "room":
            return sum(r.url.host == "room.example" for r in self.requests)
        if kind == "start":
            return sum(
                r.url.path.endswith("/start") and ROOM not in r.url.path for r in self.requests
            )
        if kind == "room start":
            return sum(r.url.path.endswith("/start") and ROOM in r.url.path for r in self.requests)
        if kind == "room list":
            return sum(r.method == "GET" and ROOM in r.url.path for r in self.requests)
        return sum(
            r.method == "GET" and r.url.host != "room.example" and ROOM not in r.url.path
            for r in self.requests
        )


def settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "live_services_fly_token": TOKEN,
        "fly_app_name": "twin-api",
        "livekit_url": "wss://room.example",
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


def waker(fake: Fake, clock: Clock, later: list[Callable[[], object]] | None = None) -> LiveWaker:
    pending = later if later is not None else []
    return LiveWaker(
        clock=clock,
        transport=httpx.MockTransport(fake),
        later=lambda _delay, call: pending.append(call),
    )


def test_wake_starts_stopped_services_and_pings_the_room() -> None:
    fake, clock = Fake(), Clock()
    state = waker(fake, clock).wake(settings())
    assert state == LiveState(room="up", services="starting")
    assert fake.calls("start") == 1 and fake.calls("room") == 1


def test_repeated_wakes_are_one_fly_call_and_start_nothing_twice() -> None:
    fake, clock = Fake(), Clock()
    live = waker(fake, clock)
    first = live.wake(settings())
    for _ in range(20):
        assert live.wake(settings()) == first
    assert fake.calls("start") == 1 and fake.calls("list") == 1
    # Still starting: asked again after PENDING_S, and a started machine is not restarted.
    fake.machines[0]["state"] = "started"
    clock.now += PENDING_S
    assert live.wake(settings()) == LiveState("up", "up")
    assert fake.calls("start") == 1 and fake.calls("list") == 2
    # Up: the answer holds for FRESH_S.
    clock.now += FRESH_S - 1
    live.wake(settings())
    assert fake.calls("list") == 2
    clock.now += 1
    live.wake(settings())
    assert fake.calls("list") == 3


def test_a_cold_room_is_starting_not_failed() -> None:
    for room in (None, 502):
        fake = Fake(state="started", room=room)
        assert waker(fake, Clock()).wake(settings()).room == "starting"


def test_a_machine_on_its_way_down_is_started_again_later() -> None:
    fake, clock = Fake(state="stopping"), Clock()
    later: list[Callable[[], object]] = []
    live = waker(fake, clock, later)
    assert live.wake(settings()).services == "starting"
    assert fake.calls("start") == 0 and len(later) == 1
    live.wake(settings())
    assert len(later) == 1  # one recheck at a time
    fake.machines[0]["state"] = "stopped"
    later.pop()()
    assert fake.calls("start") == 1


def test_development_calls_nothing() -> None:
    fake, clock = Fake(), Clock()
    live = waker(fake, clock)
    for config in (settings(live_services_fly_token=None), settings(fly_app_name=None)):
        assert live.wake(config) == LiveState("unmanaged", "unmanaged")
        live.nudge(config)
    assert fake.requests == []
    # Still a mark: a local supervisor sees the wake.
    clock.now += 5
    assert live.wanted_age() == 5


def test_failures_are_states_and_never_log_the_token(caplog: pytest.LogCaptureFixture) -> None:
    fake = Fake()
    fake.list_status = 401
    with caplog.at_level(logging.INFO, logger=live_wake.log.name):
        assert waker(fake, Clock()).wake(settings()).services == "unavailable"
    assert "HTTP 401" in caplog.text
    assert "fm2_" not in caplog.text and TOKEN not in caplog.text

    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot reach {request.url} with {TOKEN}", request=request)

    caplog.clear()
    live = LiveWaker(clock=Clock(), transport=httpx.MockTransport(broken))
    with caplog.at_level(logging.INFO, logger=live_wake.log.name):
        state = live.wake(settings())
    assert state == LiveState("starting", "unavailable")
    assert "ConnectError" in caplog.text and "fm2_" not in caplog.text


def test_no_machines_is_unavailable() -> None:
    fake = Fake()
    fake.machines = [{"id": "gone", "state": "destroyed"}]
    assert waker(fake, Clock()).wake(settings()).services == "unavailable"


def test_room_origin() -> None:
    assert room_origin("wss://hex-scene-room.fly.dev") == "https://hex-scene-room.fly.dev/"
    assert room_origin("ws://127.0.0.1:7880") == "http://127.0.0.1:7880/"
    for bad in (None, "", "ftp://x", "wss://"):
        assert room_origin(bad) is None


def test_nudge_skips_a_fresh_up_answer() -> None:
    fake = Fake(state="started")
    clock = Clock()
    live = waker(fake, clock)
    live.wake(settings())
    live.nudge(settings())
    assert fake.calls("list") == 1


# --- The route ------------------------------------------------------------------------


@pytest.fixture
def fake() -> Fake:
    return Fake()


@pytest.fixture
def client(db: Session, fake: Fake, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    config = settings(
        api_write_token=WRITE,
        api_phone_key_hash=phone_key.hash_key(KEY, salt=b"0123456789abcdef", iterations=1000),
    )
    monkeypatch.setattr(live_wake, "WAKER", waker(fake, Clock()))
    app = create_app(config)
    app.state.rate_limits = RateLimits(clock=Clock())

    def override_db() -> Iterator[Session]:
        yield db

    app.dependency_overrides[_db] = override_db
    with TestClient(app) as test_client:
        yield test_client


def headers(token: str, ip: str = "203.0.113.9") -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "Fly-Client-IP": ip}


def test_route_accepts_the_phone_key_and_the_write_token(client: TestClient) -> None:
    for token in (KEY, WRITE):
        response = client.post("/api/v1/live/wake", headers=headers(token))
        assert response.status_code == 200
        assert response.json() == {"room": "up", "services": "starting"}
        assert response.headers["Cache-Control"] == "no-store"


def test_route_refuses_anyone_else(client: TestClient, fake: Fake) -> None:
    assert client.post("/api/v1/live/wake").status_code == 401
    assert client.post("/api/v1/live/wake", headers=headers("wrong")).status_code == 401
    assert fake.requests == []


def test_route_is_rate_limited_per_client(client: TestClient, fake: Fake) -> None:
    codes = [
        client.post("/api/v1/live/wake", headers=headers(WRITE)).status_code
        for _ in range(LIVE_WAKE.burst + 1)
    ]
    assert codes[:-1] == [200] * LIVE_WAKE.burst and codes[-1] == 429
    other = client.post("/api/v1/live/wake", headers=headers(WRITE, ip="198.51.100.4"))
    assert other.status_code == 200
    assert fake.calls("list") == 1


def test_active_scenes_reports_the_wanted_age(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def nobody() -> list[object]:
        return []

    client.app.dependency_overrides[scenes.room_sensors] = nobody  # type: ignore[attr-defined]
    response = client.get("/api/v1/scenes/active", headers=headers(WRITE))
    assert response.status_code == 200 and "X-Live-Wanted-Age" not in response.headers
    client.post("/api/v1/live/wake", headers=headers(WRITE))
    response = client.get("/api/v1/scenes/active", headers=headers(WRITE))
    assert response.headers["X-Live-Wanted-Age"] == "0"


def test_a_phone_grant_nudges_the_live_stack(monkeypatch: pytest.MonkeyPatch) -> None:
    """A scan that starts long after the app's pre-wake still wakes the services."""
    clock = Clock()
    live = waker(Fake(state="started"), clock)
    monkeypatch.setattr(live_wake, "WAKER", live)
    woke: list[Settings] = []
    monkeypatch.setattr(live, "wake", woke.append)
    scene = uuid.uuid4()
    device = SimpleNamespace(retired=False, kind="phone", scene_id=scene, id=uuid.uuid4())
    scan = SimpleNamespace(scene_id=scene, pose=None, result="new")
    config = settings(livekit_api_key="key", livekit_api_secret="s" * 32)
    grant = places.grant_for(config, scan, device)  # type: ignore[arg-type]
    assert grant.token
    assert live.wanted_age() == 0
    deadline = time.monotonic() + 2
    while not woke and time.monotonic() < deadline:
        time.sleep(0.01)
    assert woke == [config]


def test_the_services_token_is_redacted_from_every_log() -> None:
    from app.observability import Redactor

    redact = Redactor.for_settings(settings(live_room_fly_token=ROOM_TOKEN))
    for token in (TOKEN, ROOM_TOKEN):
        line = f"header {token} bare {token.removeprefix('FlyV1 ')}"
        assert "fm2_" not in redact(line)


def test_a_room_token_starts_the_room_through_the_machines_api() -> None:
    fake, clock = Fake(), Clock()
    state = waker(fake, clock).wake(settings(live_room_fly_token=ROOM_TOKEN))
    assert state == LiveState(room="starting", services="starting")
    assert fake.calls("room start") == 1 and fake.calls("room") == 0


def test_discovery_sees_a_stopped_room_without_waking_it() -> None:
    fake, clock = Fake(), Clock()
    live = waker(fake, clock)
    config = settings(live_room_fly_token=ROOM_TOKEN)
    assert live.room_stopped(config)
    assert live.room_stopped(config)
    assert fake.calls("room list") == 1  # cached
    clock.now += live_wake.ROOM_SEEN_S
    fake.room_machines[0]["state"] = "started"
    assert not live.room_stopped(config)
    # A phone grant clears the cache: the next discovery asks again.
    fake.room_machines[0]["state"] = "stopped"
    assert not live.room_stopped(config)
    live.nudge(settings(live_services_fly_token=None, live_room_fly_token=ROOM_TOKEN))
    assert live.room_stopped(config)
    assert fake.room == 200 and fake.calls("room") == 0


def test_discovery_asks_the_room_whenever_it_cannot_tell() -> None:
    fake, clock = Fake(), Clock()
    live = waker(fake, clock)
    assert not live.room_stopped(settings())  # no room token
    assert not live.room_stopped(settings(live_room_fly_token=ROOM_TOKEN, fly_app_name=None))
    fake.list_status = 500
    assert not live.room_stopped(settings(live_room_fly_token=ROOM_TOKEN))
    fake.list_status = 200
    fake.room_machines = []
    clock.now += live_wake.ROOM_SEEN_S
    assert not live.room_stopped(settings(live_room_fly_token=ROOM_TOKEN))


def test_active_scenes_skip_a_stopped_room(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = Fake()
    monkeypatch.setattr(live_wake, "WAKER", waker(fake, Clock()))

    def no_room(*_: object) -> None:
        raise AssertionError("a stopped room was asked")

    from livekit import api as livekit_api

    monkeypatch.setattr(livekit_api, "LiveKitAPI", no_room)
    config = settings(
        live_room_fly_token=ROOM_TOKEN, livekit_api_key="k", livekit_api_secret="s" * 32
    )
    assert asyncio.run(scenes.room_sensors(config)) == []


def test_camera_grant_wakes_services_but_worker_does_not(monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import Mock

    scene = uuid.uuid4()
    device = uuid.uuid4()
    config = settings(livekit_api_key="k", livekit_api_secret="s" * 32)
    nudge = Mock()
    monkeypatch.setattr(live_wake.WAKER, "nudge", nudge)
    monkeypatch.setattr(scenes, "scene", Mock())
    monkeypatch.setattr(
        scenes, "sensor", Mock(return_value=SimpleNamespace(id=device, kind="camera"))
    )
    scenes.room_grant(
        scene, GrantRequest(role="worker"), Mock(), config, Mock(state=SimpleNamespace())
    )
    nudge.assert_not_called()
    scenes.room_grant(
        scene,
        GrantRequest(role="sensor", sensor_id=device),
        Mock(),
        config,
        Mock(state=SimpleNamespace()),
    )
    nudge.assert_called_once_with(config)


def test_grant_does_not_wait_for_discovery_or_spawn_one_thread_per_grant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unittest.mock import Mock

    live = waker(Fake(), Clock())
    thread = Mock()
    monkeypatch.setattr(threading, "Thread", thread)
    seen_lock = Mock()
    monkeypatch.setattr(live, "_seen_lock", seen_lock)
    for _ in range(20):
        live.nudge(settings())
    assert live._seen_invalidated.is_set()
    thread.return_value.start.assert_called_once()


def test_wake_just_before_idle_exit_recovers_a_late_stop() -> None:
    fake, clock = Fake(state="started"), Clock()
    later: list[Callable[[], object]] = []
    live = waker(fake, clock, later)
    assert live.wake(settings()).services == "up"
    # Discovery already sampled the old mark, but Fly hadn't seen the exit yet.
    fake.machines[0]["state"] = "stopped"
    clock.now += live_wake.RECHECK_AFTER_S
    assert len(later) == 1
    later.pop()()
    assert fake.calls("start") == 1
    assert not later
