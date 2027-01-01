"""Who gets the live-preview L4, and for how long a day (cost cap, 2026-12).

* **Estimated container time.** A container is billed from its cold start to its
  scale-down: every call's wall time (a cold start lands in the first) plus the warm idle
  after it, up to the function's `scaledown_window` (infra/modal/live_preview.py).
* **A daily budget held by the API** (`POST /live/gpu`, app/services/live_gpu.py), shared
  by every scene and every restart. The API reserves a call before dispatch and settles
  it once after success. Capped, off, or with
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
from uuid import uuid4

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
    """Pay through scaledown on success, subtracting any already paid overlap."""

    def __init__(self, scaledown: float = SCALEDOWN_S) -> None:
        self.scaledown = scaledown
        self.paid_until = 0.0

    def finish(self, began: float, ended: float) -> float:
        start = max(began, self.paid_until)
        self.paid_until = ended + self.scaledown
        return max(0.0, self.paid_until - start)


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
        self.reservation: str | None = None

    async def allowed(self) -> bool:
        key = str(uuid4())
        granted = await self._report({"reserveId": key})
        self.reservation = key if granted else None
        return granted

    async def settle(self, seconds: float) -> None:
        key, self.reservation = self.reservation, None
        if key:
            await self._report({"settleId": key, "seconds": round(seconds, 3)})

    async def _report(self, body: dict[str, Any]) -> bool:
        try:
            async with asyncio.timeout(5):
                answer = await self.send(self.url, body)
            state = answer["state"]
            if state not in ("gpu", "off", "busy", "capped"):
                state = "unavailable"
        except (aiohttp.ClientError, OSError, KeyError, TypeError, ValueError):
            state = "unavailable"
        if state != self.state:
            # One line per change, so a capped day says so once (relayed by the supervisor).
            print(json.dumps({"event": "gpu_budget", "state": state}), flush=True)
            self.state = state
        return state == "gpu"


class Lease:
    """One reservation held across a run of short calls, renewed behind them.

    A live scan makes a call every 1.6 s. Asking the API around each one put its video in the
    hands of one slow answer: a real scan lost its last minute of 3D to two of them. Here the
    calls run on a reservation already granted, and only a renewal that fails for a whole
    minute stops them. Every call still runs inside a reservation: one starts within `HOLD_S`
    of the grant and lasts at most 60 s (infra/modal/live_vision.py), and the API counts a
    reservation for 180 s (`CALL_SECONDS`)."""

    RENEW_S = 60.0
    HOLD_S = 120.0
    #: Settled this long after the last call, so an ended scan frees its place.
    IDLE_S = 8.0

    def __init__(
        self,
        budget: Budget,
        clock: Callable[[], float] = time.monotonic,
        *,
        background: bool = False,
    ) -> None:
        self.background = background
        if background:
            budget.url += "?background=true"
        self.budget, self.clock = budget, clock
        self.granted = 0.0
        self.seconds = 0.0
        self.calls = 0
        self.renewal: asyncio.Task[None] | None = None
        self.idle: asyncio.Task[None] | None = None

    def age(self) -> float:
        return self.clock() - self.granted

    async def __aenter__(self) -> None:
        self.calls += 1
        if self.idle:
            self.idle.cancel()
            self.idle = None
        try:
            if self.renewal and (self.budget.reservation is None or self.age() >= self.HOLD_S):
                await asyncio.wait([self.renewal])
            if self.budget.reservation is not None and self.age() >= self.HOLD_S:
                await self.close()
            if self.budget.reservation is None:
                began = self.clock()
                if self.background:
                    # Close may cross the grant. Drain that one reply so we
                    # can return an unused reservation without dispatching.
                    admission = asyncio.create_task(reserved(self.budget, wait=0))
                    try:
                        await asyncio.shield(admission)
                    except asyncio.CancelledError:
                        await asyncio.gather(admission, return_exceptions=True)
                        await self.close()
                        raise
                else:
                    await reserved(self.budget)
                self.granted = began
            elif self.age() >= self.RENEW_S and self.renewal is None:
                self.renewal = asyncio.create_task(self.renew())
        except BaseException:
            self.calls -= 1
            raise

    async def __aexit__(self, *_: object) -> None:
        self.calls -= 1
        if not self.calls:
            if self.background:
                await asyncio.shield(self.close())
            else:
                self.idle = asyncio.create_task(self.rest())

    def spend(self, seconds: float) -> None:
        self.seconds += seconds

    async def renew(self) -> None:
        old, began = self.budget.reservation, self.clock()
        try:
            if not await self.budget.allowed():
                # Asked again with the next call. The old one still covers it.
                self.budget.reservation = old
                return
            new, self.budget.reservation = self.budget.reservation, old
            await self.close()
            self.budget.reservation, self.granted = new, began
        finally:
            self.renewal = None

    async def rest(self) -> None:
        await asyncio.sleep(self.IDLE_S)
        self.idle = None
        if self.renewal:
            await asyncio.wait([self.renewal])
        if not self.calls:
            await self.close()

    async def close(self) -> None:
        seconds, self.seconds = self.seconds, 0.0
        await self.budget.settle(seconds)


#: How long a call waits when other people's scans have every GPU, or the API is slow.
BUSY_WAIT_S = 15.0


async def reserved(budget: Budget, wait: float = BUSY_WAIT_S, pause: float = 0.5) -> None:
    """The budget's yes for one call. Waits its turn while others have every GPU."""
    until = time.monotonic() + wait
    while not await budget.allowed():
        if budget.state not in ("busy", "unavailable") or time.monotonic() >= until:
            raise RuntimeError("Live GPU budget closed")
        await asyncio.sleep(pause)


class Policy:
    """Scanning phones and browsers always; other sensors only inside a change burst."""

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
        if isinstance(kind, str) and kind in CHANGES:
            self.until = self.clock() + self.burst

    async def wants(self, sensor: str) -> bool:
        if sensor not in self.kinds:
            kind = await self.kind(sensor)
            if kind is not None:
                self.kinds[sensor] = kind
        return self.kinds.get(sensor) in ("phone", "browser") or self.clock() < self.until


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

    def __init__(self, policy: Policy, budget: Budget) -> None:
        self.policy, self.budget = policy, budget
        self.sensor = ""

    def still_wanted(self) -> bool:
        return (
            self.policy.kinds.get(self.sensor) == "phone" or self.policy.clock() < self.policy.until
        )

    async def admit(self, sensor: str) -> bool:
        wanted = await self.policy.wants(sensor)
        self.sensor = sensor
        # A browser's tiles stay as the CPU made them: its GPU time goes to finding its cameras
        # (tools/live/vision). Asking here would only take a slot from that.
        if not wanted or not self.still_wanted() or not await self.budget.allowed():
            return False
        # The reservation round trip may have outlasted a camera burst.
        if not self.still_wanted():
            await self.budget.settle(0)
            return False
        return True
