"""Where customer runs execute on Modal: our own runner and hosted Claude Code.

The adapter behind `agent_runs.machines`. Its callers check ownership, route and state under
the run's lock; nothing here reads the database. A terminal link goes to the browser and is
never logged.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from importlib.util import find_spec
from time import time
from urllib.parse import urlencode, urlsplit
from uuid import UUID

from app.config import Settings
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


@dataclass(frozen=True)
class ModalMachines:
    settings: Settings
    storage: ObjectStorage

    def spawn(self, scene_id: UUID, run_id: UUID) -> None:
        import modal

        modal.Function.from_name(*RUNNER).spawn(str(scene_id), str(run_id))

    def start_claude(
        self, scene_id: UUID, run_id: UUID, place_key: str, save_key: str | None
    ) -> str:
        """Start a fresh machine, with the saved work folder of an earlier run if there is one."""
        url = self.settings.public_api_base
        if urlsplit(url).scheme != "https":
            raise MachineUnavailableError
        try:
            import modal

            credentials: dict[str, str | None] = {"WORLDOPS_PLACE_KEY": place_key}
            if save_key:
                credentials["RESTORE_URL"] = self.storage.presign_get(save_key, expires_in=300)
            age = self.settings.agent_machine_max_hours * 3600
            sandbox = modal.Sandbox.create(
                "python",
                "-I",
                "-m",
                "machine",
                str(run_id),
                str(self.settings.agent_machine_idle_min * 60),
                str(age),
                app=modal.App.lookup(APP, create_if_missing=True),
                name=f"run-{run_id}",
                image=modal.Image.from_name(IMAGE),
                env={
                    "WORLDOPS_URL": url,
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
            log.warning("Machine for run %s did not start: %s", run_id, type(exc).__name__)
            raise MachineUnavailableError from None

    def terminal(self, run_id: UUID, sandbox_id: str) -> str:
        try:
            import modal

            # Modal authenticates this metadata on both the page and the WebSocket upgrade.
            credentials = modal.Sandbox.from_id(sandbox_id).create_connect_token(
                port=PORT, user_metadata={"run": str(run_id), "expires": int(time()) + 60}
            )
            url = urlsplit(str(credentials.url))
            if url.scheme != "https" or not url.hostname or not credentials.token:
                raise MachineUnavailableError
            return url._replace(
                query=urlencode({"_modal_connect_token": credentials.token}), fragment=""
            ).geturl()
        except Exception:
            raise MachineUnavailableError from None

    def kill(self, sandbox_id: str) -> None:
        """Works for both routes. A machine that is already gone counts as stopped."""
        import modal

        try:
            modal.Sandbox.from_id(sandbox_id).terminate()
        except modal.exception.NotFoundError:
            pass
        except Exception:
            raise MachineUnavailableError from None


def connect(settings: Settings, storage: ObjectStorage) -> ModalMachines | None:
    """Also while customers' runs are off, so switching them off still stops live machines."""
    return ModalMachines(settings, storage) if find_spec("modal") else None
