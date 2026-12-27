"""Pre-waking the live room and the scene services before a scan (cost cap, 2026-12).

Both Fly apps stop when idle (infra/livekit/fly.toml, infra/scene-services/fly.toml).
The phone app calls `POST /live/wake` when it comes to the foreground and the web viewer
when a place opens, so by the time anyone presses Scan both are normally up again:

* **The room** (hex-scene-room) is started through the Machines API with
  `LIVE_ROOM_FLY_TOKEN` (scoped to that app). Without that token, one GET of its
  signaling origin does it, since Fly's proxy starts it on any request; a GET that times
  out has still made the proxy start it, so the answer is "starting". The room token
  also lets `/scenes/active` see a stopped room and answer without waking it
  (`room_stopped`), so polling discovery does not keep the room up.
* **The services** (hex-scene-services) have no public service, so nothing but the
  Machines API starts them: a deploy token scoped to that app (`LIVE_SERVICES_FLY_TOKEN`,
  staged by .github/scripts/scene_room.py) lists its machines and starts stopped ones.
  They are a pool, one builder per scan (live_builders.py), so a wake starts only enough
  for one idle builder to be up beside the busy ones.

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
from app.services import live_builders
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
#: How long "every room machine is stopped" is believed (see `room_stopped`).
ROOM_SEEN_S = 3.0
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
        demand: Callable[[], tuple[frozenset[str], int]] | None = None,
    ) -> None:
        self._clock = clock
        self._transport = transport
        self._later = later or _later
        self._demand = demand or (lambda: live_builders.BUILDERS.demand())
        self._checked_for: tuple[frozenset[str], int] | None = None
        self._lock = threading.Lock()
        self._nudging = threading.Lock()
        self._state: LiveState | None = None
        self._checked_at = 0.0
        self._wanted_at: float | None = None
        self._recheck = False
        self._seen_lock = threading.Lock()
        self._seen_invalidated = threading.Event()
        self._room_seen: bool | None = None
        self._room_seen_at = 0.0

    def wanted_age(self) -> float | None:
        """Seconds since the last wake or nudge, or None if there has been none."""
        wanted = self._wanted_at
        return None if wanted is None else max(0.0, self._clock() - wanted)

    def wake(self, settings: Settings) -> LiveState:
        """Mark the live stack wanted, start whatever is stopped, and say what is up."""
        self._wanted_at = self._clock()
        return self._wake(settings, checks=3)

    def _wake(self, settings: Settings, checks: int) -> LiveState:
        if not managed(settings):
            return LiveState("unmanaged", "unmanaged")
        with self._lock:
            demand = self._demand()
            if (
                self._state is not None
                and self._checked_for == demand
                and self._clock() - self._checked_at < self._ttl()
            ):
                return self._state
            with ThreadPoolExecutor(max_workers=2) as pool:
                room = pool.submit(self._room, settings)
                services, stopping = self._services(settings, *demand)
                state = LiveState(room.result(), services)
            self._state, self._checked_at, self._checked_for = state, self._clock(), demand
            # Fly can still report "started" after the supervisor's last poll.
            # Verify once after the exit race, and bound retries during outages.
            verify = (checks == 3 and services == "up") or stopping or services == "unavailable"
            if checks and verify and not self._recheck:
                self._recheck = True
                self._later(RECHECK_AFTER_S, lambda: self._again(settings, checks - 1))
        if state.room != "up" or state.services != "up":
            log.info("live wake: room %s, services %s", state.room, state.services)
        return state

    def nudge(self, settings: Settings) -> None:
        """What a phone grant calls: mark wanted and wake off the request path."""
        self._wanted_at = self._clock()
        # Never take the discovery lock on the grant path: it spans a Fly request.
        # The background wake also invalidates any listing still in flight.
        self._seen_invalidated.set()
        if not managed(settings):
            return
        if (
            self._state == LiveState("up", "up")
            and self._checked_for == self._demand()
            and self._clock() - self._checked_at < FRESH_S
        ):
            return
        if not self._nudging.acquire(blocking=False):
            return

        def run() -> None:
            try:
                self.wake(settings)
            finally:
                self._nudging.release()

        try:
            threading.Thread(target=run, daemon=True).start()
        except RuntimeError:
            self._nudging.release()
            log.warning("live wake: could not schedule background wake")

    def _again(self, settings: Settings, checks: int) -> None:
        with self._lock:
            self._recheck = False
            self._state = None
        self._wake(settings, checks)

    def _ttl(self) -> float:
        return FRESH_S if self._state == LiveState("up", "up") else PENDING_S

    def room_stopped(self, settings: Settings) -> bool:
        """True when Fly says every room machine is stopped, so no sensor can be present.

        `/scenes/active` answers [] then instead of asking the room, which through Fly's
        proxy would start it: an index page or the supervisor polling would otherwise
        keep the room up forever. False whenever it cannot tell (no room token, a failed
        listing). Cached for `ROOM_SEEN_S`; a wake or nudge clears the cache.
        """
        token = settings.live_room_fly_token
        if not token or not settings.fly_app_name:
            return False
        with self._seen_lock:
            now = self._clock()
            if (
                self._room_seen is None
                or self._seen_invalidated.is_set()
                or now - self._room_seen_at >= ROOM_SEEN_S
            ):
                self._seen_invalidated.clear()
                machines = self._list(token, settings.live_room_app, "room")
                self._room_seen = bool(machines) and all(
                    state in _STARTABLE for _, state in machines or []
                )
                self._room_seen_at = now
            return self._room_seen

    def _room(self, settings: Settings) -> State:
        self._seen_invalidated.set()
        if settings.live_room_fly_token:
            state, _ = self._bring_up(settings.live_room_fly_token, settings.live_room_app, "room")
            self._seen_invalidated.set()
            return state
        # Without a room token: any request through Fly's proxy starts the room.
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

    def _services(
        self, settings: Settings, busy: frozenset[str], spares: int
    ) -> tuple[State, bool]:
        token = settings.live_services_fly_token or ""
        return self._bring_up(token, settings.live_services_app, "services", busy, spares)

    def _client(self, token: str) -> httpx.Client:
        return httpx.Client(
            base_url=FLY_MACHINES_API,
            headers={"Authorization": _authorization(token)},
            timeout=FLY_TIMEOUT_S,
            transport=self._transport,
        )

    def _list(self, token: str, app: str, label: str) -> list[tuple[str, str]] | None:
        """(id, state) of every live machine, or None if Fly could not be asked."""
        try:
            with self._client(token) as client:
                listing = client.get(f"/apps/{app}/machines")
                listing.raise_for_status()
                machines = _machines(listing.json())
        except (httpx.HTTPError, ValueError) as error:
            log.warning("live wake: could not list %s machines: %s", label, _why(error))
            return None
        return [
            (str(m.get("id", "")), str(m.get("state", "")))
            for m in machines
            if m.get("id") and str(m.get("state", "")) not in _GONE
        ]

    def _bring_up(
        self,
        token: str,
        app: str,
        label: str,
        busy: frozenset[str] = frozenset(),
        spares: int | None = None,
    ) -> tuple[State, bool]:
        """Start the app's stopped machines. Its state, and whether one was stopping.

        With `spares`, only until that many machines outside `busy` are up or starting. The
        state is then the spare's: what a scan starting now would get. With every machine
        busy it is "up", because a busy builder takes the scan too (live_builders.py).
        """
        machines = self._list(token, app, label)
        if machines is None:
            return "unavailable", False
        if not machines:
            log.warning("live wake: %s app has no machine to start", label)
            return "unavailable", False
        working = [m for m in machines if m[0] in busy and m[1] == "started"]
        # Running ones first, so a stopped machine is started only if they are too few.
        machines = sorted(
            (m for m in machines if m not in working), key=lambda m: m[1] in _STARTABLE
        )
        states: list[State] = []
        ready = 0
        stopping = False
        with self._client(token) as client:
            for machine_id, state in machines:
                if spares is not None and state in _STARTABLE and ready >= spares:
                    break
                if state == "started":
                    ready += 1
                    states.append("up")
                elif state in _STARTABLE:
                    try:
                        client.post(f"/apps/{app}/machines/{machine_id}/start").raise_for_status()
                    except httpx.HTTPError as error:
                        log.warning("live wake: could not start %s: %s", label, _why(error))
                        states.append("unavailable")
                        continue
                    log.info("live wake: started %s machine %s", label, machine_id)
                    ready += 1
                    states.append("starting")
                else:
                    ready += state != "stopping"
                    stopping = stopping or state == "stopping"
                    states.append("starting")
        if spares is not None and ready >= spares:
            stopping = False  # another machine stands in for the one going down
        for wanted in ("up", "starting"):
            if wanted in states:
                return wanted, stopping
        return ("up" if working else "unavailable"), stopping


def _later(delay_s: float, call: Callable[[], object]) -> None:
    timer = threading.Timer(delay_s, call)
    timer.daemon = True
    timer.start()


#: The process's waker (see the class note). Tests replace it.
WAKER = LiveWaker()
