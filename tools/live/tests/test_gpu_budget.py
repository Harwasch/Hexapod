"""The live-preview GPU's gate (buildup/budget.py). No Modal, room or API calls."""

import io
import json
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import aiohttp
import numpy as np

from buildup.budget import BURST_S, Budget, Gate, GpuMeter, Policy, api_root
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
    meter.start(0)
    meter.finish(12)  # a cold start lands in the first call
    meter.start(20)  # 8 s warm idle
    meter.finish(25)
    meter.start(500)  # scaled down after 30 s: only 30 billed
    meter.finish(502)
    meter.close(1000)
    assert meter.take() == (12 + 8 + 5 + 30 + 2 + 30, 3)
    assert meter.take() == (0, 0)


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
    api = Api(["gpu", "capped", aiohttp.ClientError(), "gpu"])
    budget = Budget("https://api.example/api/v1/scenes/abc", send=api)
    meter = GpuMeter()
    assert await budget.allowed(meter)
    meter.pending, meter.calls = 40.0, 2
    assert not await budget.allowed(meter)
    meter.pending, meter.calls = 5.0, 1
    # API unreachable: no GPU, and the spend is kept for the next report.
    assert not await budget.allowed(meter)
    assert await budget.allowed(meter)
    assert [body for _, body in api.sent] == [
        {"seconds": 0, "calls": 0},
        {"seconds": 40, "calls": 2},
        {"seconds": 5, "calls": 1},
        {"seconds": 5, "calls": 1},
    ]
    assert {url for url, _ in api.sent} == {"https://api.example/api/v1/live/gpu"}
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [e["state"] for e in events] == ["gpu", "capped", "unavailable", "gpu"]


def packet(identity: str, data: Any, topic: str = "state") -> Any:
    body = data if isinstance(data, bytes) else json.dumps(data).encode()
    return SimpleNamespace(topic=topic, participant=SimpleNamespace(identity=identity), data=body)


async def test_phones_get_the_gpu_and_fixed_cameras_only_in_a_burst() -> None:
    now = [0.0]
    kinds = {"phone1": "phone", "tapo1": "tapo"}
    lookups: list[str] = []

    async def kind(sensor: str) -> str | None:
        lookups.append(sensor)
        return kinds.get(sensor)

    policy = Policy(kind, clock=lambda: now[0])
    assert await policy.wants("phone1")
    assert not await policy.wants("tapo1")
    assert not await policy.wants("unknown")
    moved = {"op": "event", "event": {"kind": "moved"}}
    # Only a worker's significant change opens a burst.
    for ignored in (
        packet("sensor:x", moved),
        packet("worker:a", {"op": "event", "event": {"kind": "entered"}}),
        packet("worker:a", moved, topic="pose"),
        packet("worker:a", b"not json"),
        packet("worker:a", {"op": "upsert"}),
    ):
        policy.observe(ignored)
    assert not await policy.wants("tapo1")
    policy.observe(packet("worker:a", moved))
    now[0] = BURST_S - 1
    assert await policy.wants("tapo1")
    now[0] = BURST_S
    assert not await policy.wants("tapo1")
    assert lookups == ["phone1", "tapo1", "unknown"]  # cached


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
    gate = Gate(Policy(kind), Budget("https://a/api/v1/scenes/s", send=api), GpuMeter())
    assert not await gate.admit("tapo1")
    assert api.sent == []


def test_api_root() -> None:
    assert api_root("https://x/api/v1/scenes/123") == "https://x/api/v1"
