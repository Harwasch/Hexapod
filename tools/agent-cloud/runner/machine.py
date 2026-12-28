"""Reserve Sandbox time ahead of each ten-minute boundary."""

import asyncio
import math
from dataclasses import dataclass

import modal

from . import retry
from .api import Reservation, RunAPI
from .money import LIMIT, machine_units

SLICE = 600
LEAD = 60


@dataclass
class Meter:
    api: RunAPI
    current: Reservation
    start: float
    elapsed: int = 0
    following: Reservation | None = None
    pending: asyncio.Task[None] | None = None
    closing: bool = False

    @classmethod
    async def begin(cls, api: RunAPI) -> "Meter":
        initial = await api.reserve("modal", None, machine_units(SLICE))
        return cls(api, initial, retry.now())

    async def update(self) -> None:
        # A cancelled monitor must not abandon a reservation whose reply is in flight.
        self.pending = asyncio.create_task(self._rollover())
        await asyncio.shield(self.pending)
        self.pending = None

    async def _rollover(self) -> None:
        while not self.closing and self.elapsed + SLICE < LIMIT:
            boundary = self.elapsed + SLICE
            if retry.now() - self.start < boundary - LEAD:
                return
            if self.following is None:
                async with self.api.billing:
                    if self.closing:
                        return
                    self.following = await self.api.reserve("modal", None, machine_units(SLICE))
            if self.closing or retry.now() - self.start < boundary:
                return
            previous = self.current
            self.current, self.following = self.following, None
            self.elapsed = boundary
            await self.api.settle(previous, machine_units(SLICE))

    async def close(self, box: modal.Sandbox | None) -> None:
        self.closing = True
        end = None
        try:
            if box is not None:
                await box.terminate.aio(wait=True)
                end = retry.now()
        finally:
            if self.pending is not None:
                await asyncio.gather(self.pending, return_exceptions=True)
            seconds = None if end is None else max(0, math.ceil(end - self.start) - self.elapsed)
            actual = seconds
            if self.following is not None and seconds is not None:
                actual = min(seconds, SLICE)
            try:
                await self.api.settle(
                    self.current, None if actual is None else machine_units(actual)
                )
            finally:
                if self.following is not None:
                    extra = None if seconds is None else machine_units(max(0, seconds - SLICE))
                    await self.api.settle(self.following, extra)
