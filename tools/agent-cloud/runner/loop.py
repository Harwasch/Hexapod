"""Run both models against one place, with a separate allowance for final touches."""

import asyncio
from asyncio import timeout
from collections.abc import Awaitable, Callable
from contextlib import suppress

import modal
from anthropic import AsyncAnthropic
from openai import AsyncOpenAI

from .api import Progress, RunAPI, Stop
from .calls import Model, StageDeclined, count_tokens, paid
from .machine import Meter
from .money import LIMIT
from .providers import CHECKPOINT, Astra, Opus, Result
from .sandbox import Workspace

COMPACT_AT = 150_000
BEAT_SECONDS = 15
TOUCH_PERCENT = 15


async def tools(api: RunAPI, workspace: Workspace, progress: Progress, model: Model) -> bool:
    try:
        calls = model.calls()
    except Stop:
        raise
    except Exception as exc:
        raise Stop("provider_error") from exc
    if not calls:
        return False
    results: list[Result] = []
    for call in calls:
        await api.beat()
        if not call.valid():
            results.append((call, "Invalid tool or arguments. Use the exact tool schema."))
            continue
        if call.name == "finish":
            return False
        value = await workspace.execute(call)
        if call.name == "shell":
            await progress.check(api)
        results.append((call, value))
    model.append(results)
    return True


async def stage(
    api: RunAPI, workspace: Workspace, start: Callable[[str], Model], budget: int, notes: str
) -> str | None:
    progress = await Progress.start(api)
    model = start(notes)
    floor = max(0, await api.remaining() - budget)
    while True:
        count = await count_tokens(api, model)
        compact = count >= COMPACT_AT
        if compact:
            model.prompt(CHECKPOINT)
            count = await count_tokens(api, model)
        if not await paid(api, model, count, floor):
            return "cap_reached"
        try:
            if not model.truncated():
                more = await tools(api, workspace, progress, model)
                if not more and not compact:
                    return None
        except Stop as exc:
            if exc.reason == "no_gain":
                return exc.reason
            raise
        if compact:
            model = start(await workspace.notes())


async def work(
    api: RunAPI, workspace: Workspace, claude: AsyncAnthropic, openai: AsyncOpenAI, available: int
) -> None:
    touches = available * TOUCH_PERCENT // 100
    built = await stage(api, workspace, lambda notes: Opus(claude, notes), available - touches, "")
    with suppress(StageDeclined):
        finished = await stage(
            api, workspace, lambda notes: Astra(openai, notes), touches, await workspace.notes()
        )
        if finished:
            raise Stop(finished)
    if built == "cap_reached":
        raise Stop(built)


async def monitor(api: RunAPI) -> None:
    while True:
        await asyncio.sleep(BEAT_SECONDS)
        await api.beat()


async def renew(meter: Meter) -> None:
    while True:
        await asyncio.sleep(BEAT_SECONDS)
        await meter.update()


async def run(
    api: RunAPI,
    launch: Callable[[str], Awaitable[modal.Sandbox]],
    claude: AsyncAnthropic,
    openai: AsyncOpenAI,
) -> str | None:
    try:
        await api.claim()
    except Stop as exc:
        # A second dispatch can lose the claim. It has no authority to end the run.
        return exc.reason

    box: modal.Sandbox | None = None
    machine: Meter | None = None
    reason = None

    async def build(available: int) -> None:
        nonlocal box
        box = await launch(api.place_key)
        # A slow launch can finish after the key was revoked or replaced.
        await api.beat()
        await api.state("running", box.object_id)
        await work(api, Workspace(box, api.place_key), claude, openai, available)

    try:
        async with timeout(LIMIT):
            await api.beat()
            remaining = await api.remaining()
            if remaining <= 0:
                raise Stop("cap_reached")
            machine = await Meter.begin(api)
            task = asyncio.create_task(build(machine.current.left))
            tasks = [task, asyncio.create_task(monitor(api)), asyncio.create_task(renew(machine))]
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for completed in done:
                    completed.result()
            finally:
                for pending in tasks:
                    pending.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
    except Stop as exc:
        reason = exc.reason
    except asyncio.CancelledError:
        reason = "machine_lost"
        raise
    except TimeoutError:
        reason = "max_age"
    except Exception:
        reason = "machine_lost"
    finally:
        if box is not None and not api.detached and reason not in {"cancelled", "agent_disabled"}:
            # A failed save must not mask an already measured result or skip cleanup.
            with suppress(Exception):
                async with asyncio.timeout(60):
                    await Workspace(box, api.place_key).text("worldops save")
        # Let the API commit key revocation before local teardown. A late bill is still valid.
        try:
            if not api.detached:
                await api.state(end_status(reason), reason=reason)
        except Stop as exc:
            if reason is None or exc.reason in {"agent_disabled", "cancelled"}:
                reason = exc.reason
        finally:
            if machine is not None:
                try:
                    await machine.close(box)
                except Exception:
                    reason = reason or "machine_lost"
    return reason


def end_status(reason: str | None) -> str:
    if reason in {"agent_disabled", "cancelled"}:
        return "cancelled"
    if reason in {"machine_lost", "provider_error", "refusal"}:
        return "failed"
    return "done"
