"""Allow in-flight scene writes to finish before an idle group is retired."""

import os
from collections.abc import Awaitable, Callable
from functools import wraps
from pathlib import Path
from typing import ParamSpec, TypeVar

P = ParamSpec("P")
T = TypeVar("T")


def scene_job(fn: Callable[P, Awaitable[T]]) -> Callable[P, Awaitable[T]]:
    @wraps(fn)
    async def run(*args: P.args, **kwargs: P.kwargs) -> T:
        folder, url = os.getenv("LIVE_STATE"), os.getenv("SCENE_URL")
        if not folder or not url:
            return await fn(*args, **kwargs)

        import fcntl

        # All workers on this supervisor share the same private directory.
        # A crash closes the descriptor, so a dead job cannot pin a group.
        scene = url.rsplit("/", 1)[-1]
        with (Path(folder) / f"jobs-{scene}.lock").open("a") as job:
            fcntl.flock(job, fcntl.LOCK_SH)
            return await fn(*args, **kwargs)

    return run
