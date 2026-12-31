"""One speculative scan per open view, shared by the place's viewers."""

from __future__ import annotations

import asyncio
import ctypes
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, suppress
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING

from draw.frames import Row
from draw.scene import Scene, placed_rows, read_scene, scan_key, scene_rows
from register.mesh import stopped

if TYPE_CHECKING:
    from draw.worker import Client

OPEN_SECONDS = 60
REOPEN_SECONDS = 20
# Leave room for the cache, temporary GLB textures and the live workers.
MIN_FREE_BYTES = 768 << 20


def enough_memory() -> bool:
    if sys.platform != "linux":
        return True
    try:
        mem = Path("/proc/meminfo").read_text().split("MemAvailable:")[1]
        if int(mem.split()[0]) * 1024 < MIN_FREE_BYTES:
            return False
        root = Path("/sys/fs/cgroup")
        path = Path("/proc/self/cgroup").read_text().split("0::")[-1].strip()
        group = root / path.lstrip("/")
        if not (group / "memory.max").exists():
            group = root
        while True:
            limit = group / "memory.max"
            if (
                limit.exists()
                and (value := limit.read_text().strip()) != "max"
                and int(value) - int((group / "memory.current").read_text()) < MIN_FREE_BYTES
            ):
                return False
            if group == root:
                return True
            group = group.parent
    except (OSError, IndexError, ValueError):
        return False


def trim() -> None:
    # The many small depth buffers can stay resident in glibc arenas long
    # after the last reference goes away. Return free pages on eviction.
    if sys.platform == "linux":
        with suppress(AttributeError):
            ctypes.CDLL(None).malloc_trim(0)


def lower_priority() -> None:
    # Linux nice belongs to the calling thread. Retire it instead of trying
    # to raise its priority again (which would need extra privileges).
    # Not SCHED_IDLE: on a busy CPU it could hold the GIL, or a batch that a
    # draw is waiting for, without ever running.
    if sys.platform == "linux":
        os.nice(19)


class Preload:
    def __init__(self, client: Client):
        self.client = client
        self.viewers: dict[str, asyncio.TimerHandle] = {}
        self.task: asyncio.Task[Scene | None] | None = None
        self.pending: asyncio.Task[list[Row]] | None = None
        self.key: tuple = ()
        self.drawing = False
        self.next_open = 0.0
        self.delayed: asyncio.TimerHandle | None = None
        self.drop_after_draw = False

    def notice(self, viewer: str, opened: bool) -> None:
        first = not self.viewers
        previous = self.viewers.pop(viewer, None)
        if previous:
            previous.cancel()
        if not opened:
            if previous and not self.viewers:
                self.client.closed()
                self.drop()
            return
        loop = asyncio.get_running_loop()
        self.viewers[viewer] = loop.call_later(OPEN_SECONDS, self.notice, viewer, False)
        self.client.opened()
        if first:
            self.drop_after_draw = False
            if self.next_open > loop.time():
                self.delayed = loop.call_at(self.next_open, self.start)
            else:
                self.start()

    def start(self) -> None:
        self.delayed = None
        if self.drawing or self.client.scan_cache.value is not None or self.task:
            return
        self.next_open = asyncio.get_running_loop().time() + REOPEN_SECONDS
        if enough_memory():
            self.task = asyncio.create_task(self.load())
            self.task.add_done_callback(self.finished)

    def finished(self, task: asyncio.Task[Scene | None]) -> None:
        if self.task is task:
            self.task = None
            self.key = ()
            if self.client.scan_cache.value is None:
                asyncio.get_running_loop().call_soon(trim)

    async def fetch(self) -> list[Row]:
        return placed_rows(await self.client.get("/draw/snapshot"))

    async def snapshot(self) -> list[Row]:
        # Share an outstanding GET. After it completes every draw checks
        # the current revisions, evidence, poses and corrected lenses.
        if self.task and not self.pending:
            await asyncio.sleep(0)  # Let a just-opened view start its GET.
        if self.pending and not self.pending.done() and not self.pending.cancelling():
            with suppress(Exception):
                return await asyncio.shield(self.pending)
        return await self.fetch()

    async def load(self) -> Scene | None:
        closed = False
        check_at = 0.0

        def stop() -> bool:
            nonlocal check_at
            if closed:
                return True
            if not self.drawing and monotonic() >= check_at:
                check_at = monotonic() + 0.5
                return not enough_memory()
            return False

        token = stopped.set(stop)
        # Executors start lazily. Keep the large native allocations on one
        # thread per priority and retire both when this read ends.
        pools = ExitStack()
        idle = pools.enter_context(ThreadPoolExecutor(1, initializer=lower_priority))
        regular = pools.enter_context(ThreadPoolExecutor(1))
        try:
            self.pending = asyncio.create_task(self.fetch())
            rows = await self.pending
            self.key = scan_key(*scene_rows(rows, None))
            return await read_scene(
                rows,
                self.client.preview,
                None,
                cache=self.client.scan_cache,
                small=self.client.thumbnail,
                pool=lambda: regular if self.drawing else idle,
                pace=lambda: not self.drawing,
            )
        except Exception:  # noqa: BLE001 - best effort only
            # Optional preparation cannot fail a draw. A real read can retry.
            return None
        finally:
            closed = True
            stopped.reset(token)
            self.pending = None
            await asyncio.to_thread(pools.close)

    async def join(self, rows: list[Row], hidden: str | None) -> Scene | None:
        task = self.task
        if not task or task.cancelling():
            return None
        if self.key == scan_key(*scene_rows(rows, hidden)):
            result = await asyncio.shield(task)
            if result:
                frames, mesh, sources = result
                return frames, mesh, sources.copy()
        else:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        return None

    def drop(self) -> None:
        if self.delayed:
            self.delayed.cancel()
            self.delayed = None
        if self.drawing:
            self.drop_after_draw = True
            return
        self.drop_after_draw = False
        cached = self.client.scan_cache.value is not None
        self.key = ()
        self.client.scan_cache.clear()
        if self.task and not self.task.cancelling():
            self.task.cancel()
        elif cached:
            asyncio.get_running_loop().call_soon(trim)

    async def close(self) -> None:
        for timer in self.viewers.values():
            timer.cancel()
        self.viewers.clear()
        self.client.closed()
        self.drop()
        if self.task:
            await asyncio.gather(self.task, return_exceptions=True)
