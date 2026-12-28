"""Modal boundary for hosted terminals. Only the browser uses the returned URL."""

from __future__ import annotations

import logging
from time import time
from typing import TYPE_CHECKING
from urllib.parse import urlencode, urlsplit
from uuid import UUID

if TYPE_CHECKING:
    from app.config import Settings
    from app.models.agent_run import AgentRun
    from app.storage.base import ObjectStorage

log = logging.getLogger(__name__)

RUNNER = ("agent-cloud", "run_ours")
APP = "worldops-machines"
IMAGE = "worldops-machine:v1"
PORT = 8080
MACHINE_CPU = 2
MACHINE_MEMORY_MIB = 8192
# The supervisor verifies tmpfs and creates this with mode 0700 before dropping privileges.
SANDBOX_HOME = "/dev/shm/home"  # noqa: S108


class MachineUnavailableError(Exception):
    """Do not forward SDK exceptions or credentials to a request log."""


def start_machine(
    run: AgentRun,
    *,
    settings: Settings,
    place_key: str,
    worldops_url: str,
    storage: ObjectStorage,
) -> str:
    """Return sandbox_id for a claimed run. On continuation pass its saved work key."""
    if (
        run.route != "claude"
        or run.status not in {"queued", "starting"}
        or run.sandbox_id
        or not place_key
        or urlsplit(worldops_url).scheme != "https"
    ):
        raise MachineUnavailableError
    try:
        import modal

        credentials: dict[str, str | None] = {"WORLDOPS_PLACE_KEY": place_key}
        if run.save_key:
            credentials["RESTORE_URL"] = storage.presign_get(run.save_key, expires_in=300)
        age = settings.agent_machine_max_hours * 3600
        sandbox = modal.Sandbox.create(
            "python",
            "-I",
            "-m",
            "machine",
            str(run.id),
            str(settings.agent_machine_idle_min * 60),
            str(age),
            app=modal.App.lookup(APP, create_if_missing=True),
            name=f"run-{run.id}",
            image=modal.Image.from_name(IMAGE),
            env={
                "WORLDOPS_URL": worldops_url,
                "HOME": SANDBOX_HOME,
                "CLAUDE_CONFIG_DIR": f"{SANDBOX_HOME}/.claude",
            },
            secrets=[modal.Secret.from_dict(credentials)],
            workdir="/work",
            timeout=age,
            cpu=MACHINE_CPU,
            memory=MACHINE_MEMORY_MIB,
        )
        return str(sandbox.object_id)
    except Exception as exc:
        # The message could quote the key or the restore link, so only its type is logged.
        log.warning("Machine for run %s did not start: %s", run.id, type(exc).__name__)
        raise MachineUnavailableError from None


def terminal_link(run: AgentRun, *, owner_id: UUID) -> str:
    """For POST /runs/{run}/terminal after scene authorization. Return with no-store."""
    if (
        run.owner_id != owner_id
        or run.route != "claude"
        or run.status != "running"
        or not run.sandbox_id
    ):
        raise MachineUnavailableError
    try:
        import modal

        sandbox = modal.Sandbox.from_id(run.sandbox_id)
        # Modal authenticates this metadata on both the page and the WebSocket upgrade.
        credentials = sandbox.create_connect_token(
            port=PORT, user_metadata={"run": str(run.id), "expires": int(time()) + 60}
        )
        url = urlsplit(str(credentials.url))
        if url.scheme != "https" or not url.hostname or not credentials.token:
            raise MachineUnavailableError
        return url._replace(
            query=urlencode({"_modal_connect_token": credentials.token}), fragment=""
        ).geturl()
    except Exception:
        raise MachineUnavailableError from None


def stop_machine(sandbox_id: str) -> None:
    """For cancellation and the sweeper. Never collect sandbox output.

    A machine that is already gone counts as stopped, or the sweeper would retry it forever.
    """
    import modal

    try:
        modal.Sandbox.from_id(sandbox_id).terminate()
    except modal.exception.NotFoundError:
        pass
    except Exception:
        raise MachineUnavailableError from None


def spawn_ours(scene_id: UUID, run_id: UUID) -> None:
    """Start our own runner (tools/agent-cloud). It claims the run, so it gets no key here."""
    import modal

    modal.Function.from_name(*RUNNER).spawn(str(scene_id), str(run_id))
