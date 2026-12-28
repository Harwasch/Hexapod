"""Only the reason for stopping crosses the terminal boundary."""

import asyncio
import contextlib
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Literal, NotRequired, TypedDict

import aiohttp

from machine.work import save

SAVE_INTERVAL = 300
BEAT_INTERVAL = 30
BEAT_GRACE = 15 * 60
FINAL_REPORT_BUDGET = 20
REPORT_ERRORS = (aiohttp.ClientError, OSError, ValueError, KeyError, TypeError)

# Modal can kill the entrypoint at the configured deadline, even during an upload.
FINAL_SAVE_BUDGET = 60


class Beat(TypedDict):
    state: Literal["running", "paused", "done"]
    reason: NotRequired[str]


Report = Callable[[Beat], Awaitable[bool]]


class PlanLimit:
    """Match across reads and terminal colour changes without retaining a transcript."""

    phrases = (
        "you've hit your limit",
        "you've hit your session limit",
        "you've hit your weekly limit",
        "you've hit your usage limit",
        "you've reached your usage limit",
        "you've reached your session limit",
        "you've reached your plan limit",
        "claude usage limit reached",
        "claude ai usage limit reached",
        "plan usage limit reached",
    )
    prefixes = frozenset(phrase[:i] for phrase in phrases for i in range(1, len(phrase) + 1))

    def __init__(self) -> None:
        self.prefix = ""
        self.escape = ""

    def detected(self, data: str) -> bool:
        for char in data.lower().replace("\u2019", "'"):
            if char == "\x1b":
                self.escape = "start"
            elif self.escape == "start":
                self.escape = "csi" if char == "[" else ""
            elif self.escape == "csi":
                if "@" <= char <= "~":
                    self.escape = ""
            else:
                self.prefix += char
                while self.prefix and self.prefix not in self.prefixes:
                    self.prefix = self.prefix[1:]
                if self.prefix in self.phrases:
                    return True
        return False


@dataclass
class Lifetime:
    idle: int
    age: int
    started: float = field(default_factory=time.monotonic)
    last_activity: float = field(init=False)
    plan_limit_at: float | None = None
    ended: asyncio.Event = field(default_factory=asyncio.Event)
    reason: str | None = None

    def __post_init__(self) -> None:
        self.last_activity = self.started

    def finish(self) -> None:
        self.ended.set()

    def stop(self, reason: str) -> None:
        if not self.ended.is_set():
            self.reason = reason
            self.ended.set()

    def check(self, now: float) -> None:
        if now >= self.started + self.age - FINAL_SAVE_BUDGET:
            self.stop("max_age")
        elif now >= self.last_activity + self.idle:
            self.stop("plan_limit" if self.plan_limit_at is not None else "idle")


async def beat(client: aiohttp.ClientSession, kit: Mapping[str, str], body: Beat) -> bool:
    base = kit["WORLDOPS_URL"].rstrip("/").removesuffix("/mcp")
    if not base.endswith("/api/v1"):
        base += "/api/v1"
    async with client.post(
        base + "/agent/run/beat",
        headers={"Authorization": "Bearer " + kit["WORLDOPS_PLACE_KEY"]},
        json=body,
        allow_redirects=False,
        timeout=aiohttp.ClientTimeout(total=5),
    ) as response:
        if response.status in (401, 403, 404):
            return True
        response.raise_for_status()
        return bool((await response.json())["stop"])


async def final_report(report: Report, body: Beat) -> None:
    deadline = time.monotonic() + FINAL_REPORT_BUDGET
    delay = 1
    while (remaining := deadline - time.monotonic()) > 0:
        try:
            async with asyncio.timeout(remaining):
                await report(body)
            return
        except REPORT_ERRORS:
            await asyncio.sleep(min(delay, max(0, deadline - time.monotonic())))
            delay = min(delay * 2, BEAT_INTERVAL)


async def save_work(kit: Mapping[str, str]) -> bool:
    try:
        return await asyncio.to_thread(save, kit)
    except Exception:
        # A broken archive must not prevent the final beat or expose file contents.
        return False


async def supervise(
    life: Lifetime,
    kit: Mapping[str, str],
    report: Report,
    close_terminal: Callable[[], Awaitable[None]],
) -> None:
    next_save = life.started + SAVE_INTERVAL
    next_beat = last_answer = life.started
    retry = 1
    remote_stop = False
    upload: asyncio.Task[bool] | None = None
    try:
        while not life.ended.is_set():
            now = time.monotonic()
            life.check(now)
            if life.ended.is_set():
                break
            if now >= last_answer + BEAT_GRACE:
                life.stop("machine_lost")
                break
            if now >= next_beat:
                # Schedule retries on the supervisor clock so saves and idle checks keep running.
                try:
                    async with asyncio.timeout(last_answer + BEAT_GRACE - now):
                        remote_stop = await report({"state": "running"})
                except REPORT_ERRORS:
                    next_beat = time.monotonic() + retry
                    retry = min(retry * 2, BEAT_INTERVAL)
                else:
                    if remote_stop:
                        life.stop("cancelled")
                        break
                    last_answer = time.monotonic()
                    next_beat = last_answer + BEAT_INTERVAL
                    retry = 1
            if now >= next_save and (upload is None or upload.done()):
                upload = asyncio.create_task(save_work(kit))
                next_save = now + SAVE_INTERVAL
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(life.ended.wait(), timeout=1)
    finally:
        await close_terminal()
        if upload is not None:
            await upload
        saved = await save_work(kit)

    if remote_stop:
        return
    if life.reason is None:
        await final_report(report, {"state": "done"})
    else:
        reason = life.reason if saved else "machine_lost"
        await final_report(report, {"state": "paused", "reason": reason})
