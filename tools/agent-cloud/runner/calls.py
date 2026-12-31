"""Provider retries always go through token sizing and a fresh charge."""

import asyncio
import time
from email.utils import parsedate_to_datetime

import anthropic
import httpx2
import openai

from . import retry
from .api import RunAPI, Stop
from .money import PROVIDERS, Usage, output_limit, worst_case
from .providers import Astra, Opus

type Model = Opus | Astra
WINDOW = 10 * 60
#: One answer of 32,000 tokens can take longer than the retry window.
ANSWER = 20 * 60


def retry_after(exc: Exception) -> float | None:
    if isinstance(exc, (anthropic.APIStatusError, openai.APIStatusError)):
        # A server-sent error after an HTTP 200 interrupts the stream.
        if exc.status_code not in {200, 429} and not 500 <= exc.status_code < 600:
            return None
        value = exc.response.headers.get("retry-after", "0")
        try:
            return float(value)
        except ValueError:
            try:
                return parsedate_to_datetime(value).timestamp() - time.time()
            except (ValueError, TypeError, OverflowError):
                return 0
    if isinstance(
        exc,
        (
            anthropic.APIConnectionError,
            openai.APIConnectionError,
            httpx2.TransportError,
            TimeoutError,
            EOFError,
            ConnectionError,
        ),
    ):
        return 0
    return None


async def pause(backoff: retry.Backoff, exc: Exception) -> None:
    delay = retry_after(exc)
    if delay is None or not await backoff.wait(delay):
        raise Stop("provider_error") from exc


class StageDeclined(Exception):
    """The optional stage ends without discarding the completed model."""


async def count_tokens(api: RunAPI, model: Model) -> int:
    backoff = retry.Backoff(WINDOW)
    while True:
        if api.check_providers and isinstance(model, Astra) and not await api.beat():
            raise StageDeclined
        try:
            async with asyncio.timeout(backoff.deadline - retry.now()):
                return await model.count()
        except Exception as exc:
            await pause(backoff, exc)


async def paid(api: RunAPI, model: Model, count: int, floor: int) -> bool:
    backoff = None
    while True:
        allowed = await api.beat()
        if api.check_providers and isinstance(model, Astra) and not allowed:
            raise StageDeclined
        async with api.billing:
            remaining = await api.remaining()
            if backoff and retry.now() >= backoff.deadline:
                raise Stop("provider_error")
            limit = output_limit(model.model, count, remaining - floor)
            if not limit:
                return False
            units = worst_case(model.model, count, limit).units()
            charge = await api.reserve(PROVIDERS[model.model], model.model, units)
        if backoff and retry.now() >= backoff.deadline:
            await api.settle(charge, Usage(0, 0).units())
            raise Stop("provider_error")
        if remaining - charge.reserved < floor:
            # A newer server price can invalidate the local estimate.
            await api.settle(charge, Usage(0, 0).units())
            return False
        if api.check_providers and isinstance(model, Astra) and not await api.beat():
            await api.settle(charge, Usage(0, 0).units())
            raise StageDeclined
        try:
            async with asyncio.timeout(ANSWER):
                actual = (await model.send(limit)).units()
        except asyncio.CancelledError:
            await api.settle(charge, None)
            raise
        except Exception as exc:
            rejected = isinstance(exc, (anthropic.APIStatusError, openai.APIStatusError)) and (
                exc.status_code in {429, 529}
            )
            await api.settle(charge, Usage(0, 0).units() if rejected else None)
            # The window runs from the first failure, not from the start of a long answer.
            backoff = backoff or retry.Backoff(WINDOW)
            await pause(backoff, exc)
        else:
            await api.settle(charge, actual)
            return True
