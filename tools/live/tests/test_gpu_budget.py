"""The live-preview GPU's gate (buildup/budget.py). No Modal, room or API calls."""

import asyncio
import io
import json
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import aiohttp
import numpy as np
import pytest

from buildup.budget import BURST_S, Budget, Gate, GpuMeter, Lease, Policy, api_root
from buildup.geometry import Frame, fit
from buildup.refine import Refiner
from buildup.worker import Tile


def seed() -> Tile:
    frame = Frame(
        "phone1",
        1,
        np.array([0, 0, 0, 0, 0, 0, 1.0]),
        np.array([1, 1, 0.5, 0.5]),
        np.full((3, 4), 2000, np.uint16),
        np.full((18, 32, 3), 64, np.uint8),
    )
    return Tile([frame], fit([frame.samples()]))


def response(tile: Tile, before: float, after: float) -> bytes:
    result = io.BytesIO()
    np.savez(result, **vars(tile.cloud), loss=[before, after])
    return result.getvalue()


def test_meter_charges_calls_plus_billed_idle() -> None:
    meter = GpuMeter(scaledown=30)
    # Each success pays the idle tail up front. Overlapping tails count once.
    assert meter.finish(0, 12) == 42
    assert meter.finish(20, 25) == 13
    assert meter.finish(500, 502) == 32


class Api:
    def __init__(self, states: list[Any]) -> None:
        self.states = states
        self.sent: list[tuple[str, dict[str, Any]]] = []

    async def __call__(self, url: str, body: dict[str, Any]) -> dict[str, Any]:
        self.sent.append((url, body))
        state = self.states.pop(0)
        if isinstance(state, Exception):
            raise state
        return {"state": state}


async def test_budget_reports_spend_and_fails_closed(capsys: Any) -> None:
    api = Api(["gpu", aiohttp.ClientError(), "busy", "capped", "off", "unsafe text", "gpu"])
    budget = Budget("https://api.example/api/v1/scenes/abc", send=api)
    assert await budget.allowed()
    await budget.settle(40)
    # Lost completion leaves the reservation in place. Never retry a debit.
    assert api.sent[1][1] == {"settleId": api.sent[0][1]["reserveId"], "seconds": 40}
    for _ in range(4):
        assert not await budget.allowed()
    assert await budget.allowed()
    assert len({body["reserveId"] for _, body in api.sent if "reserveId" in body}) == 6
    assert {url for url, _ in api.sent} == {"https://api.example/api/v1/live/gpu"}
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [e["state"] for e in events] == [
        "gpu",
        "unavailable",
        "busy",
        "capped",
        "off",
        "unavailable",
        "gpu",
    ]


async def test_no_gpu_when_reservation_fails() -> None:
    for error in (aiohttp.ClientError(), TimeoutError(), KeyError(), OSError()):
        assert not await Budget("https://example", send=Api([error])).allowed()


def packet(identity: str, data: Any, topic: str = "state") -> Any:
    body = data if isinstance(data, bytes) else json.dumps(data).encode()
    return SimpleNamespace(topic=topic, participant=SimpleNamespace(identity=identity), data=body)


async def test_phones_get_the_gpu_and_fixed_cameras_only_in_a_burst() -> None:
    now = [0.0]
    kinds = {"phone1": "phone", "web1": "browser", "tapo1": "tapo"}
    lookups: list[str] = []

    async def kind(sensor: str) -> str | None:
        lookups.append(sensor)
        return kinds.get(sensor)

    policy = Policy(kind, clock=lambda: now[0])
    assert await policy.wants("phone1")
    assert await policy.wants("web1")
    assert not await policy.wants("tapo1")
    assert not await policy.wants("unknown")
    moved = {"op": "event", "event": {"kind": "moved"}}
    # Only a worker's significant change opens a burst.
    for ignored in (
        packet("sensor:x", moved),
        packet("worker:a", {"op": "event", "event": {"kind": "entered"}}),
        packet("worker:a", moved, topic="pose"),
        packet("worker:a", b"not json"),
        packet("worker:a", {"op": "event", "event": {"kind": []}}),
        packet("worker:a", {"op": "upsert"}),
    ):
        policy.observe(ignored)
    assert not await policy.wants("tapo1")
    policy.observe(packet("worker:a", moved))
    now[0] = BURST_S - 1
    assert await policy.wants("tapo1")
    now[0] = BURST_S
    assert not await policy.wants("tapo1")
    assert lookups == ["phone1", "web1", "tapo1", "unknown"]  # cached


async def test_refiner_keeps_the_cpu_tile_when_not_admitted() -> None:
    tile = seed()
    writer = AsyncMock()
    remote = AsyncMock(return_value=response(tile, 1, 0.5))
    gate = AsyncMock()
    gate.admit.return_value = False
    await Refiner(remote, gate)(tile, 3, writer)
    remote.assert_not_awaited()
    writer.commit.assert_not_awaited()
    gate.admit.assert_awaited_once_with(tile.frames[0].sensor)
    gate.admit.return_value = True
    await Refiner(remote, gate)(tile, 4, writer)
    writer.commit.assert_awaited_once()


async def test_gate_asks_the_budget_only_for_a_wanted_sensor() -> None:
    async def kind(sensor: str) -> str | None:
        return "tapo"

    api = Api(["gpu"])
    gate = Gate(Policy(kind), Budget("https://a/api/v1/scenes/s", send=api))
    assert not await gate.admit("tapo1")
    assert api.sent == []


async def test_a_browsers_tiles_never_take_a_gpu_slot() -> None:
    api = Api([])
    gate = Gate(Policy(AsyncMock(return_value="browser")), Budget("https://a", send=api))
    assert not await gate.admit("web1")
    assert api.sent == []


def test_api_root() -> None:
    assert api_root("https://x/api/v1/scenes/123") == "https://x/api/v1"


async def test_camera_burst_expiring_during_reservation_releases_the_debit() -> None:
    now = [0.0]
    policy = Policy(AsyncMock(return_value="tapo"), clock=lambda: now[0])
    policy.observe(packet("worker:a", {"op": "event", "event": {"kind": "added"}}))
    sent = []

    async def send(url: str, body: dict[str, Any]) -> dict[str, Any]:
        sent.append(body)
        now[0] += BURST_S
        return {"state": "gpu"}

    gate = Gate(policy, Budget("https://api.example", send=send))
    assert not await gate.admit("camera")
    assert sent[1] == {"settleId": sent[0]["reserveId"], "seconds": 0}


class Ledger:
    """The API's side: which reservations run, and what was settled."""

    def __init__(self) -> None:
        self.state = "gpu"
        self.open: list[str] = []
        self.settled: list[float] = []
        self.asked = 0

    async def __call__(self, url: str, body: dict) -> dict:
        self.asked += 1
        if self.state == "unavailable":
            raise OSError
        if key := body.get("settleId"):
            self.open.remove(key)
            self.settled.append(body["seconds"])
            return {"state": "gpu"}
        if self.state == "gpu":
            self.open.append(body["reserveId"])
        return {"state": self.state}


async def test_a_scan_outlives_an_api_that_stops_answering() -> None:
    api, now = Ledger(), [0.0]
    lease = Lease(Budget("https://a/api/v1/scenes/s", send=api), clock=lambda: now[0])

    async def call() -> None:
        async with lease:
            lease.spend(1.6)
        await asyncio.sleep(0)
        if lease.renewal:
            await lease.renewal

    for _ in range(20):
        now[0] += 1.6
        await call()
    assert api.asked == 1  # not twice a window
    api.state = "unavailable"
    while now[0] < 110:
        now[0] += 1.6
        await call()
    api.state = "gpu"
    now[0] += 1.6
    await call()
    # Renewed without a gap: one reservation, and all the time so far paid for.
    assert len(api.open) == 1 and lease.age() == 0
    assert sum(api.settled) + lease.seconds == pytest.approx(now[0] // 1.6 * 1.6, abs=1.7)


async def test_a_lease_never_covers_a_call_past_its_reservation() -> None:
    api, now = Ledger(), [0.0]
    lease = Lease(Budget("https://a/api/v1/scenes/s", send=api), clock=lambda: now[0])
    async with lease:
        lease.spend(5)
    api.state = "capped"
    now[0] = Lease.HOLD_S
    with pytest.raises(RuntimeError):
        async with lease:
            raise AssertionError("ran without a reservation")
    assert api.open == [] and api.settled == [5]
    assert lease.calls == 0


async def test_an_ended_scan_frees_its_place(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Lease, "IDLE_S", 0)
    api = Ledger()
    lease = Lease(Budget("https://a/api/v1/scenes/s", send=api))
    async with lease:
        lease.spend(3)
    assert api.open
    assert lease.idle
    await lease.idle
    assert api.open == [] and api.settled == [3]
