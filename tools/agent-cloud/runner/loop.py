"""Run both models against one place. Never retry a paid request."""

import asyncio
import math
import time
from asyncio import timeout
from collections.abc import Awaitable, Callable

import modal
from anthropic import AsyncAnthropic
from openai import AsyncOpenAI

from .api import Progress, Reservation, RunAPI, Stop
from .money import LIMIT, PROVIDERS, Usage, machine_units, worst_case
from .providers import Astra, Opus, Result
from .sandbox import Workspace

COMPACT_AT = 64_000
BEAT_SECONDS = 15
TOUCH_PERCENT = 15


def touch_budget(available: int) -> int:
    return available * TOUCH_PERCENT // 100


async def stage(
    api: RunAPI,
    workspace: Workspace,
    progress: Progress,
    start: Callable[[str], Opus | Astra],
    budget: int,
    notes: str,
) -> bool:
    """Return False on exhausting this model's share after a successful turn."""
    started = False
    model = start(notes)
    provider = PROVIDERS[model.model]
    remaining = await api.remaining()
    floor = max(0, remaining - budget)
    while True:
        try:
            count = await model.count()
            if count >= COMPACT_AT:
                model = start(await workspace.notes())
                count = await model.count()
                if count >= COMPACT_AT:
                    raise Stop("provider_error")
            units = worst_case(model.model, count, model.max_tokens).units()
            await api.beat()
            if started:
                remaining = await api.remaining()
            charge = await api.reserve(provider, model.model, units)
            if remaining - charge.reserved < floor:
                # Only the server knows the price. Release an unused reservation in full.
                await api.settle(charge, Usage(0, 0).units())
                if not started:
                    raise Stop("cap_reached")
                return False
            try:
                actual = (await model.send()).units()
            except (Exception, asyncio.CancelledError):
                await api.settle(charge, None)
                raise
            await api.settle(charge, actual)
            started = True
            calls = model.calls()
        except Stop:
            raise
        except Exception as exc:
            # A lost response leaves its reservation in place. Never log prompts or exceptions.
            raise Stop("provider_error") from exc
        if not calls:
            return True
        results: list[Result] = []
        for call in calls:
            await api.beat()
            if call.name == "finish":
                return True
            value = await workspace.execute(call)
            if call.name == "shell":
                await progress.check(api)
            results.append((call, value))
        model.append(results)


async def work(
    api: RunAPI,
    workspace: Workspace,
    claude: AsyncAnthropic,
    openai: AsyncOpenAI,
    available: int,
) -> None:
    progress = await Progress.start(api)
    touches = touch_budget(available)
    built = await stage(
        api, workspace, progress, lambda notes: Opus(claude, notes), available - touches, ""
    )
    finished = await stage(
        api,
        workspace,
        progress,
        lambda notes: Astra(openai, notes),
        touches,
        await workspace.notes(),
    )
    if not finished or not built:
        raise Stop("cap_reached")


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
    machine: Reservation | None = None
    started = 0.0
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
            machine = await api.reserve("modal", None, machine_units(LIMIT))
            started = time.monotonic()
            task = asyncio.create_task(build(machine.left))
            try:
                # Image startup, a stream or Blender may outlive several heartbeats.
                while not (await asyncio.wait({task}, timeout=BEAT_SECONDS))[0]:
                    await api.beat()
                task.result()
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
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
                    await close_machine(api, machine, box, started)
                except Exception:
                    reason = reason or "machine_lost"
    return reason


def end_status(reason: str | None) -> str:
    if reason in {"agent_disabled", "cancelled"}:
        return "cancelled"
    if reason in {"machine_lost", "provider_error", "refusal"}:
        return "failed"
    return "done"


async def close_machine(
    api: RunAPI,
    machine: Reservation,
    box: modal.Sandbox | None,
    started: float,
) -> None:
    actual = None
    try:
        if box is not None:
            await box.terminate.aio(wait=True)
            actual = machine_units(math.ceil(time.monotonic() - started))
    finally:
        await api.settle(machine, actual)
