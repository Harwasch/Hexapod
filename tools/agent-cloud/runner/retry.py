"""Monotonic retry windows for the API and providers."""

import asyncio
import time


def now() -> float:
    return time.monotonic()


async def sleep(seconds: float) -> None:
    await asyncio.sleep(seconds)


class Backoff:
    def __init__(self, seconds: int):
        self.deadline = now() + seconds
        self.delay = 1

    async def wait(self, minimum: float = 0) -> bool:
        left = self.deadline - now()
        if left <= 0:
            return False
        await sleep(min(left, max(self.delay, minimum)))
        self.delay = min(30, self.delay * 2)
        return now() < self.deadline
