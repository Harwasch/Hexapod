"""Who gets the live-preview L4, and for how long a day (cost cap, 2026-12).

* **Metered as Modal bills it.** A container is billed from its cold start to its
  scale-down: every call's wall time (a cold start lands in the first) plus the warm idle
  after it, up to the function's `scaledown_window` (infra/modal/live_preview.py).
* **A daily budget held by the API** (`POST /live/gpu`, app/services/live_gpu.py), shared
  by every scene and every restart. The worker reports what it spent and asks before each
  call; a call starts only while today's total is under the budget. Capped, off, or with
  the API unreachable, the tile keeps its CPU preview (fail closed: never spend blind).
* **Phones get it; always-on cameras only in a change burst.** A fixed camera observes all
  day, so its tiles are refined on the GPU only for `BURST_S` after the change worker
  flags a significant change in the scene (a `moved`, `removed` or `added` event on the
  room's `state` topic). Anything whose kind cannot be read counts as always-on.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from typing import Any

import aiohttp
from livekit import rtc

from link import post, scene_headers

#: infra/modal/live_preview.py's scaledown_window: billed idle after each call.
SCALEDOWN_S = 30
#: How long a significant change opens the GPU to always-on cameras.
BURST_S = 60.0
#: The change engine's event kinds that count as significant (change/engine.py).
CHANGES = frozenset({"moved", "removed", "added"})


class GpuMeter:
    """Container seconds not yet charged: calls plus the warm idle between them."""

    def __init__(self, scaledown: float = SCALEDOWN_S) -> None:
        self.scaledown = scaledown
        self.pending = 0.0
        self.calls = 0
        self.ended: float | None = None
        self.began: float | None = None

    def start(self, now: float) -> None:
        if self.ended is not None:
            self.pending += min(max(0.0, now - self.ended), self.scaledown)
            self.ended = None
        self.began = now

    def finish(self, now: float) -> None:
        if self.began is not None:
            self.pending += max(0.0, now - self.began)
            self.calls += 1
        self.began, self.ended = None, now

    def close(self, now: float) -> None:
        """The container's last idle before Modal scales it down."""
        self.start(now)
        self.began = None

    def take(self) -> tuple[float, int]:
        spent, calls = self.pending, self.calls
        self.pending, self.calls = 0.0, 0
        return spent, calls


def api_root(scene: str) -> str:
    """https://api/api/v1/scenes/<id> -> https://api/api/v1"""
    return scene.rsplit("/scenes/", 1)[0]


class Budget:
    """Today's budget, as the API keeps it."""

    def __init__(
        self,
        scene: str,
        send: Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]] = post,
    ) -> None:
        self.url = api_root(scene) + "/live/gpu"
        self.send = send
        self.state: str | None = None

    async def allowed(self, meter: GpuMeter) -> bool:
        seconds, calls = meter.take()
        try:
            async with asyncio.timeout(5):
                answer = await self.send(self.url, {"seconds": round(seconds, 3), "calls": calls})
            state = str(answer["state"])
        except (aiohttp.ClientError, TimeoutError, KeyError, TypeError, ValueError):
            # Not charged: put it back for the next report.
            meter.pending += seconds
            meter.calls += calls
            state = "unavailable"
        if state != self.state:
            # One line per change, so a capped day says so once (relayed by the supervisor).
            print(json.dumps({"event": "gpu_budget", "state": state}), flush=True)
            self.state = state
        return state == "gpu"


class Policy:
    """Phones always; other sensors only inside a change burst."""

    def __init__(
        self,
        kind: Callable[[str], Awaitable[str | None]],
        clock: Callable[[], float] = time.monotonic,
        burst: float = BURST_S,
    ) -> None:
        self.kind, self.clock, self.burst = kind, clock, burst
        self.until = 0.0
        self.kinds: dict[str, str | None] = {}

    def observe(self, packet: rtc.DataPacket) -> None:
        """A change worker's committed event on the room's `state` topic."""
        if packet.topic != "state" or not packet.participant:
            return
        if not packet.participant.identity.startswith("worker:") or len(packet.data) > 65536:
            return
        try:
            delta = json.loads(packet.data)
            kind = delta["event"]["kind"] if delta.get("op") == "event" else None
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
            return
        if kind in CHANGES:
            self.until = self.clock() + self.burst

    async def wants(self, sensor: str) -> bool:
        if sensor not in self.kinds:
            self.kinds[sensor] = await self.kind(sensor)
        return self.kinds[sensor] == "phone" or self.clock() < self.until


def sensor_kind(scene: str) -> Callable[[str], Awaitable[str | None]]:
    """The registered kind of a sensor (`phone`, `tapo`, ...), None if it cannot be read."""

    async def kind(sensor: str) -> str | None:
        try:
            async with (
                aiohttp.ClientSession(
                    headers=scene_headers(), timeout=aiohttp.ClientTimeout(total=5)
                ) as http,
                http.get(scene + "/sensors/" + sensor) as response,
            ):
                response.raise_for_status()
                value = (await response.json()).get("kind")
                return value if isinstance(value, str) else None
        except (aiohttp.ClientError, TimeoutError, ValueError, AttributeError):
            return None

    return kind


class Gate:
    """Both checks, in the order that spends nothing: who, then how much is left."""

    def __init__(self, policy: Policy, budget: Budget, meter: GpuMeter) -> None:
        self.policy, self.budget, self.meter = policy, budget, meter

    async def admit(self, sensor: str) -> bool:
        return await self.policy.wants(sensor) and await self.budget.allowed(self.meter)
