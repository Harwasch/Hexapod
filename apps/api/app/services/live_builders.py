"""Which live builder machine works on which scan: one builder per scan.

`hex-scene-services` is a pool of identical machines, normally stopped. Each running one
polls `/scenes/active` every two seconds, saying who it is and which scenes it holds, and
is answered with its own scenes only. So one heavy or crashing scan cannot slow or stop
another customer's.

The rules it keeps:

* **an idle builder takes a waiting scan at once.** A busy one takes it only after
  `SHARE_AFTER_S` for each scan it already has, long enough for a stopped machine to start.
  So builders share only when the pool is used up, up to their own `MAX_SCENES`.
* **a scan stays with its builder** while it is active or the builder still holds it, and
  moves only when that builder has been silent for `SILENT_AFTER_S`. That is longer than
  the supervisor can go without polling (a 9 s request plus a 12 s drain).
* **what a builder holds wins over memory.** This state lives in the API's process, like
  the wake mark (live_wake.py), because the API is one machine (fly.toml). After an API
  restart the builders' polls rebuild it, and nothing new is handed out for `SETTLE_S`, so
  a running scan is not given to a second builder first. The same goes for an outage that
  silenced every builder at once: a room that does not answer fails their polls too.
* **one idle builder stays warm.** The rest are not told about recent wakes and stop
  themselves after their idle window.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field
from uuid import UUID

SILENT_AFTER_S = 30.0
SHARE_AFTER_S = 20.0
SETTLE_S = 10.0
#: An idle builder polls every 2 s. A scan still waiting after this needs another machine.
WAITING_AFTER_S = 3.0


@dataclass(frozen=True)
class Assignment:
    scenes: list[UUID]
    #: The one idle builder to keep warm while people are using the app.
    spare: bool
    #: A scan is waiting and no idle builder has taken it: start another machine.
    short: bool


@dataclass
class _Builder:
    seen: float
    held: set[UUID] = field(default_factory=set)


class Builders:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._began = clock()
        self._lost = False
        self._builders: dict[str, _Builder] = {}
        self._claims: dict[UUID, str] = {}
        self._waiting: dict[UUID, float] = {}

    def assign(
        self, builder: str, slots: int, held: Collection[UUID], active: Sequence[UUID]
    ) -> Assignment:
        """One poll of one builder. `active` is every active scene, oldest first."""
        with self._lock:
            now = self._clock()
            self._forget(now)
            if self._lost:
                self._began, self._lost = now, False
            self._builders[builder] = _Builder(now, set(held))
            for scene in held:
                self._claims.setdefault(scene, builder)
            for scene, owner in list(self._claims.items()):
                if scene not in active and scene not in self._builders[owner].held:
                    del self._claims[scene]
            self._waiting = {
                scene: self._waiting.get(scene, now)
                for scene in active
                if scene not in self._claims
            }
            if now - self._began >= SETTLE_S:
                for scene, since in list(self._waiting.items()):
                    load = self._load(builder)
                    if load < slots and now - since >= load * SHARE_AFTER_S:
                        self._claims[scene] = builder
                        del self._waiting[scene]
            idle = [name for name in self._builders if not self._load(name)]
            return Assignment(
                scenes=[scene for scene in active if self._claims.get(scene) == builder],
                spare=bool(idle) and min(idle) == builder,
                short=any(now - since >= WAITING_AFTER_S for since in self._waiting.values()),
            )

    def demand(self) -> tuple[frozenset[str], int]:
        """Builders that have work, and how many idle ones should be up besides them."""
        with self._lock:
            now = self._clock()
            self._forget(now)
            busy = frozenset(self._claims.values())
            # An idle machine that has let a scan wait this long is not really there.
            stuck = any(now - since >= SHARE_AFTER_S for since in self._waiting.values())
            return busy, max(1, len(self._waiting) + stuck)

    def _load(self, builder: str) -> int:
        return sum(owner == builder for owner in self._claims.values())

    def _forget(self, now: float) -> None:
        for name, state in list(self._builders.items()):
            if now - state.seen >= SILENT_AFTER_S:
                del self._builders[name]
        if self._claims and not self._builders:
            self._lost = True
        self._claims = {s: b for s, b in self._claims.items() if b in self._builders}


#: The process's registry (see the module note). Tests replace it.
BUILDERS = Builders()
