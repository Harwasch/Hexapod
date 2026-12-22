"""Pre-waking the live room and the scene services before a scan (cost cap, 2026-12).

Both Fly apps stop when idle (infra/livekit/fly.toml, infra/scene-services/fly.toml).
The phone app calls `POST /live/wake` when it comes to the foreground and the web viewer
when a place opens, so by the time anyone presses Scan both are normally up again:

* **The room** (hex-scene-room) has a public HTTP service, so Fly's proxy starts it on
  any request. Waking it is one GET of its signaling origin (LiveKit answers "OK" on /).
  A GET that times out has still made the proxy start it, so the answer is "starting".
* **The services** (hex-scene-services) have no public service, so nothing but the
  Machines API starts them: a deploy token scoped to that app (`LIVE_SERVICES_FLY_TOKEN`,
  staged by .github/scripts/scene_room.py) lists its machines and starts stopped ones.

Every wake also records that the live stack is wanted. `/scenes/active` reports the age of
that mark (`X-Live-Wanted-Age`), and the supervisor stays up for its idle window after it,
so an app left open does not lose its services under it.

The rules it keeps:

* **cheap and idempotent.** One answer is shared by every caller for `FRESH_S` (or
  `PENDING_S` while something is still starting) and a lock keeps two callers from asking
  Fly at once, so a burst of wakes is one Fly call. Starting a started machine is a no-op.
* **never fatal and never secret.** A failure is a state ("unavailable") and a log line
  with an HTTP status or an error class, never a URL, header or message body.
* **nothing in development.** No token or no `FLY_APP_NAME` (Fly sets it on its machines
  only) and both states are "unmanaged" without a network call.
* **the edge of the idle exit.** A services machine found "stopping" (the supervisor just
  decided to exit) cannot be started yet, so it is looked at again `RECHECK_AFTER_S` later.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit, urlunsplit

import httpx

from app.config import Settings
from app.services.worker_wake import FLY_MACHINES_API, _authorization, _machines, _why

log = logging.getLogger("twin.live_wake")

State = Literal["up", "starting", "unavailable", "unmanaged"]
#: A GET of the room's signaling origin. A cold start takes longer; the proxy finishes it.
ROOM_TIMEOUT_S = 2.0
#: Machines API calls. Fly answers in well under a second.
FLY_TIMEOUT_S = 3.0
#: How long one answer serves every caller once both are up.
FRESH_S = 15.0
#: ... and while something is still starting, so a polling client sees it come up.
PENDING_S = 3.0
#: How long after finding the services machine on its way down to start it again.
RECHECK_AFTER_S = 10.0
_STARTABLE = frozenset({"stopped", "suspended"})
_GONE = frozenset({"destroying", "destroyed"})


@dataclass(frozen=True)
class LiveState:
    room: State
    services: State


def managed(settings: Settings) -> bool:
    return bool(settings.live_services_fly_token and settings.fly_app_name)


def room_origin(livekit_url: str | None) -> str | None:
    """wss://host -> https://host/ (ws -> http). None for anything else."""
    if not livekit_url:
        return None
    parts = urlsplit(livekit_url)
    scheme = {"wss": "https", "ws": "http", "https": "https", "http": "http"}.get(parts.scheme)
    if not scheme or not parts.hostname:
        return None
    return urlunsplit((scheme, parts.netloc, "/", "", ""))


class LiveWaker:
    """One per process: the API is one machine (fly.toml), and the mark must be shared."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        transport: httpx.BaseTransport | None = None,
        later: Callable[[float, Callable[[], object]], None] | None = None,
    ) -> None:
        self._clock = clock
        self._transport = transport
        self._later = later or _later
        self._lock = threading.Lock()
        self._state: LiveState | None = None
        self._checked_at = 0.0
        self._wanted_at: float | None = None
        self._recheck = False

    def wanted_age(self) -> float | None:
        """Seconds since the last wake or nudge, or None if there has been none."""
        wanted = self._wanted_at
        return None if wanted is None else max(0.0, self._clock() - wanted)

    def wake(self, settings: Settings) -> LiveState:
        """Mark the live stack wanted, start whatever is stopped, and say what is up."""
        self._wanted_at = self._clock()
        if not managed(settings):
            return LiveState("unmanaged", "unmanaged")
        with self._lock:
            if self._state is not None and self._clock() - self._checked_at < self._ttl():
                return self._state
            with ThreadPoolExecutor(max_workers=2) as pool:
                room = pool.submit(self._room, settings)
                services, stopping = self._services(settings)
                state = LiveState(room.result(), services)
            self._state, self._checked_at = state, self._clock()
            if stopping and not self._recheck:
                self._recheck = True
                self._later(RECHECK_AFTER_S, lambda: self._again(settings))
        if state.room != "up" or state.services != "up":
            log.info("live wake: room %s, services %s", state.room, state.services)
        return state

    def nudge(self, settings: Settings) -> None:
        """What a phone grant calls: mark wanted and wake off the request path."""
        self._wanted_at = self._clock()
        if not managed(settings):
            return
        if self._state == LiveState("up", "up") and self._clock() - self._checked_at < FRESH_S:
            return
        thread = threading.Thread(target=self.wake, args=(settings,), daemon=True)
        thread.start()

    def _again(self, settings: Settings) -> None:
        with self._lock:
            self._recheck = False
            self._state = None
        self.wake(settings)

    def _ttl(self) -> float:
        return FRESH_S if self._state == LiveState("up", "up") else PENDING_S

    def _room(self, settings: Settings) -> State:
        origin = room_origin(settings.livekit_url)
        if origin is None:
            return "unmanaged"
        try:
            with httpx.Client(timeout=ROOM_TIMEOUT_S, transport=self._transport) as client:
                response = client.get(origin)
        except httpx.TimeoutException:
            return "starting"
        except httpx.HTTPError as error:
            log.warning("live wake: room unreachable: %s", _why(error))
            return "starting"
        if response.status_code == 200:
            return "up"
        if response.status_code >= 500:
            return "starting"
        log.warning("live wake: room answered HTTP %d", response.status_code)
        return "unavailable"

    def _services(self, settings: Settings) -> tuple[State, bool]:
        """The services state, and whether a machine was on its way down."""
        token, app = settings.live_services_fly_token or "", settings.live_services_app
        states: list[State] = []
        stopping = False
        try:
            with httpx.Client(
                base_url=FLY_MACHINES_API,
                headers={"Authorization": _authorization(token)},
                timeout=FLY_TIMEOUT_S,
                transport=self._transport,
            ) as client:
                listing = client.get(f"/apps/{app}/machines")
                listing.raise_for_status()
                for machine in _machines(listing.json()):
                    machine_id, state = str(machine.get("id", "")), str(machine.get("state", ""))
                    if state in _GONE or not machine_id:
                        continue
                    if state == "started":
                        states.append("up")
                    elif state in _STARTABLE:
                        try:
                            client.post(
                                f"/apps/{app}/machines/{machine_id}/start"
                            ).raise_for_status()
                        except httpx.HTTPError as error:
                            log.warning("live wake: could not start services: %s", _why(error))
                            states.append("unavailable")
                            continue
                        log.info("live wake: started services machine %s", machine_id)
                        states.append("starting")
                    else:
                        stopping = stopping or state == "stopping"
                        states.append("starting")
        except (httpx.HTTPError, ValueError) as error:
            log.warning("live wake: could not list services machines: %s", _why(error))
            return "unavailable", False
        if not states:
            log.warning("live wake: services app has no machine to start")
            return "unavailable", False
        for wanted in ("up", "starting"):
            if wanted in states:
                return wanted, stopping
        return "unavailable", stopping


def _later(delay_s: float, call: Callable[[], object]) -> None:
    timer = threading.Timer(delay_s, call)
    timer.daemon = True
    timer.start()


#: The process's waker (see the class note). Tests replace it.
WAKER = LiveWaker()
