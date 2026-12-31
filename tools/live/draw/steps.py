"""Per-step time limits, also visible in asyncio.to_thread via context propagation."""

import asyncio
import json
import os
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

from register.mesh import checkpoint, stopped

BUDGET = {
    "capture": 30,
    "read_scan": 120,
    "choose_photos": 90,
    "live_depth": 150,
    "scan_photos": 90,
    "authorize": 20,
    "model": 450,
    "finish": 60,
}
Report = Callable[[str, dict[str, float]], Awaitable[None]]


@dataclass
class Steps:
    report: Report
    seconds: dict[str, float] = field(default_factory=dict)
    active: list[str] = field(default_factory=list)
    failed: str | None = None

    @property
    def current(self) -> str | None:
        return self.failed or (self.active[-1] if self.active else None)


tracking: ContextVar[Steps | None] = ContextVar("tracking", default=None)


@asynccontextmanager
async def budget(seconds: float) -> AsyncIterator[None]:
    closed = False
    end = time.monotonic() + seconds
    token = stopped.set(lambda: closed or time.monotonic() >= end)
    try:
        async with asyncio.timeout(seconds):
            yield
            checkpoint()
    finally:
        closed = True
        stopped.reset(token)


@asynccontextmanager
async def step(name: str) -> AsyncIterator[None]:
    steps = tracking.get()
    start = time.monotonic()
    ok = False
    if steps:
        steps.active.append(name)
    try:
        async with budget(BUDGET[name]):
            if steps:
                await steps.report(name, steps.seconds)
            yield
        ok = True
    except BaseException:
        if steps and not steps.failed:
            steps.failed = name
        raise
    finally:
        if steps:
            elapsed = round(time.monotonic() - start, 3)
            steps.seconds[name] = elapsed
            steps.active.remove(name)
            scene = os.getenv("SCENE_URL", "").rsplit("/", 1)[-1] or None
            print(
                json.dumps(
                    {
                        "event": "draw_step",
                        "worker": "draw",
                        "scene": scene,
                        "step": name,
                        "ms": round(elapsed * 1000),
                        "ok": int(ok),
                    }
                ),
                flush=True,
            )
            # One of two overlapping steps can finish well before the other.
            if ok and steps.active and not steps.failed:
                await steps.report(steps.active[-1], steps.seconds)
