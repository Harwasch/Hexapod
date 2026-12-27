"""Starting builds on Modal: one container per queued job (`BUILD_RUNNER=modal`).

The Modal half of `app/services/worker_wake.py`. Where that starts the one Fly worker
machine, this spawns `twin-builds.run_build` (infra/modal/builds.py) once per job queued.
Each container claims a job through the same `SKIP LOCKED` claim the Fly worker uses, so
the database still decides who runs what, and spawning one too many costs one container
that finds the queue empty and exits.

The rules are worker_wake's, for the same reasons:

* **after the commit**, as a FastAPI background task, so a container never polls for a
  row that is not there yet;
* **never fatal**: a spawn that fails is a log line, and worker_wake then starts the Fly
  worker, which claims from the same queue. With no Fly worker either, the job stays
  queued for the next container and `QUEUE_CHECK_URL` alerts;
* **nothing in development**: without the Modal client or a token, nothing is spawned.

`spawn` returns at once (Modal queues the call); the build's own status is the job row.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, Literal

from app.config import Settings

log = logging.getLogger("twin.build_dispatch")

Reason = Literal["enqueue", "reap"]

#: Looks up the deployed function: (app, function, environment). A test passes its own;
#: the default uses the SDK.
Lookup = Callable[[str, str, str | None], Any]


def _modal_lookup(app_name: str, function: str, environment: str | None) -> Any:
    import modal

    return modal.Function.from_name(app_name, function, environment_name=environment)


def spawn(
    settings: Settings,
    *,
    reason: Reason = "enqueue",
    count: int = 1,
    lookup: Lookup | None = None,
) -> list[str]:
    """Spawn `count` build containers. Returns the Modal call ids; never raises."""
    if count <= 0:
        return []
    try:
        function = (lookup or _modal_lookup)(
            settings.build_modal_app,
            settings.build_modal_function,
            settings.build_modal_environment,
        )
    except Exception as error:  # the SDK missing, no token, the app not deployed
        log.warning(
            "builds: could not find %s.%s on Modal: %s",
            settings.build_modal_app,
            settings.build_modal_function,
            type(error).__name__,
        )
        return []
    calls: list[str] = []
    for _ in range(count):
        try:
            call = function.spawn(reason=reason)
        except Exception as error:
            log.warning("builds: spawn failed: %s", type(error).__name__)
            continue
        calls.append(str(getattr(call, "object_id", call)))
    if calls:
        log.info("builds: spawned %d container(s) for %s: %s", len(calls), reason, ", ".join(calls))
    return calls
