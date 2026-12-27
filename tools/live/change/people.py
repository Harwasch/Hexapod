"""Latest-only, fair CPU scheduling for the change worker's placed cameras."""

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

from change.floor_pose import monochrome
from change.geometry import Box
from change.objects import Objects
from change.worker import Message, event, instant, upsert
from link import ms
from movers.detector import Detection, Detector
from movers.single import GAP_MS, Mount, Tracks, Trigger, different
from register.check import drifted

PERIOD = 500
VISIBLE_MS = 60000  # Same last-observation limit as the Live layer.
Detect = Callable[[np.ndarray], list[Detection]]


@dataclass
class Watch:
    mount: Mount
    browser: bool
    gate: Trigger = field(default_factory=Trigger)
    tracks: Tracks = field(default_factory=Tracks)
    latest: tuple[int, np.ndarray] | None = None
    received: int = -1
    checked: int = -1
    served: int = -1
    changed: int = -1
    background: np.ndarray | None = None
    clear: bool = False
    awake: bool = False

    def sample(self, sid: str, objects: Objects | None) -> None:
        # Keep sampling during CPU debt. Coalesce multiple wakes into one turn.
        if self.latest is None:
            return
        stamp, rgb = self.latest
        if self.checked >= 0 and stamp - self.checked < PERIOD:
            return
        self.checked = stamp
        previous = self.gate.reference
        night = bool(objects and objects.objects and sid in objects.versions and monochrome(rgb))
        if self.gate.wake(rgb, low_contrast=night):
            if self.gate.reference is not previous:
                self.changed = stamp
                self.clear = False
            # A clear first pass already sampled this unchanged view. The
            # object wake below schedules the independent settling pass.
            pair = objects.views.get(sid) if objects else None
            if not (self.clear and pair and pair.first and not self.tracks.active):
                self.awake = True
        if objects and objects.wake(sid, stamp, self.changed):
            self.awake = True
        if not self.awake:
            self.latest = None

    def settled(self, sid: str) -> Message | None:
        # Only compare clear views confirmed by detection. A passer-by may
        # wake the model without leaving any lasting scene change.
        view = self.gate.reference
        if not self.clear or view is None or self.checked - self.changed < 3000:
            return None
        self.clear = False
        previous, self.background = self.background, view
        if previous is None or not different(previous, view):
            return None
        return {
            "op": "event",
            "event": {
                "kind": "changed",
                "elementRefs": [],
                "time": instant(self.checked),
                "payload": {
                    "label": "Camera view",
                    "source": "live-people",
                    "provenance": "inferred",
                    "evidenceRefs": [f"{sid}:{self.checked}"],
                },
            },
        }

    def observe(
        self, sid: str, stamp: int, boxes: list[Detection], surfaces: list[Box]
    ) -> list[Message]:
        before = {t.key: t.kind for t in self.tracks.active}
        points = [(d.kind, p) for d in boxes if (p := self.mount.place(d, surfaces)) is not None]
        self.tracks.step(stamp, f"{sid}:{stamp}", points)
        ops = []
        for track in self.tracks.active:
            new = before.pop(track.key, None) is None
            if track.missed:
                continue  # Predict for association only. Leave the observation clock alone.
            ops.append(upsert(track.element(), track.stamp))
            if new:
                ops.append(
                    event(
                        "entered",
                        track.key,
                        stamp,
                        label=track.kind,
                        source="live-people",
                        provenance="observed",
                        evidenceRefs=[track.evidence],
                    )
                )
        for key, kind in before.items():
            ops.extend(lost(key, kind, stamp))
        return ops


def lost(key: str, kind: str, stamp: int) -> list[Message]:
    return [
        {"op": "remove", "id": key, "effectiveAt": instant(stamp)},
        event("lost", key, stamp, label=kind, provenance="unknown", source="live-people"),
    ]


class People:
    def __init__(self, detector: Detect | None = None) -> None:
        self.objects: Objects | None = None
        self.detector = detector
        self.loading: asyncio.Task[None] | None = None
        self.watches: dict[str, Watch] = {}
        self.sources: set[str] = set()
        self.pending: list[Message] = []
        self.retry_at = 0
        # Four shared vCPUs give 0.25 sustained cores across all workers.
        # Reserve most of that for registration, decoding and the second scene.
        self.credit = 5.0
        self.refill = time.monotonic()

    def reset(self) -> None:
        # Writer.load recovers any previously committed tracks from the snapshot.
        self.objects = None
        self.watches.clear()
        self.pending.clear()

    def retire(self, sid: str) -> None:
        if self.objects:
            self.objects.views.pop(sid, None)
        old = self.watches.pop(sid, None)
        if old:
            for track in old.tracks.active:
                self.pending.extend(lost(track.key, track.kind, max(ms(), old.received)))

    def calibrate(self, roster: list[dict]) -> None:
        sources = {
            s["id"]: s
            for s in roster
            if (s.get("kind") == "browser" or (s.get("kind") == "tapo" and s.get("bridge")))
            and not s.get("simulated")
        }
        self.sources = set(sources)
        for sid in self.watches.keys() - self.sources:
            self.retire(sid)
        for sid, s in sources.items():
            mount = Mount.read(s.get("calibration") or {})
            old = self.watches.get(sid)
            browser = s["kind"] == "browser"
            if old and old.mount == mount and old.browser == browser:
                continue
            self.retire(sid)
            if mount:
                self.watches[sid] = Watch(mount, browser)

    def offer(
        self,
        sid: str,
        stamp: int,
        rgb: np.ndarray,
        fixed: bool | None,
        pose: tuple[float, ...] | None,
    ) -> None:
        watch = self.watches.get(sid)
        if not watch or stamp <= watch.received or stamp < self.retry_at:
            return
        if watch.browser and fixed is not True:
            return
        if pose and drifted(np.array(watch.mount.camera.pose), np.array(pose)):
            self.retire(sid)
            return
        watch.received = stamp
        watch.latest = (stamp, rgb)

    def pause(self, exc: Exception) -> None:
        logging.getLogger(__name__).warning("Detection paused (%s)", type(exc).__name__)
        self.retry_at = ms() + 60000
        for key in list(self.watches):
            self.retire(key)

    async def load(self) -> None:
        try:
            self.detector = await asyncio.to_thread(Detector)
        except Exception as exc:  # noqa: BLE001 - retry without leaking redirected URLs
            self.pause(exc)
        finally:
            self.loading = None

    async def tick(self, surfaces: list[Box]) -> list[Message]:
        now = ms()
        for sid, watch in list(self.watches.items()):
            if watch.received >= 0 and now - watch.received >= VISIBLE_MS:
                self.retire(sid)
                continue
            watch.sample(sid, self.objects)
            if change := watch.settled(sid):
                self.pending.append(change)
            for track in watch.tracks.active.copy():
                if now - track.stamp >= VISIBLE_MS or (track.missed and now - track.stamp > GAP_MS):
                    self.pending.extend(lost(track.key, track.kind, now))
                    watch.tracks.active.remove(track)
        ops, self.pending = self.pending, []
        clock = time.monotonic()
        self.credit = min(5.0, self.credit + 0.08 * (clock - self.refill))
        self.refill = clock
        if now < self.retry_at or self.credit <= 0:
            return ops
        # A cold download must not hold a frame, delay roster refresh or
        # block the existing change engine. Take the newest frame when ready.
        if self.detector is None:
            if self.loading is None and any(w.awake for w in self.watches.values()):
                self.loading = asyncio.create_task(self.load())
            return ops
        # Oldest service time first. No FIFO behind an inference or an HTTP write.
        for sid, watch in sorted(self.watches.items(), key=lambda item: item[1].served):
            if watch.latest is None or not watch.awake:
                continue
            stamp, rgb = watch.latest
            if watch.served >= 0 and stamp - watch.served < PERIOD:
                continue
            if now - stamp > 500:
                continue
            watch.latest = None
            watch.awake = False
            watch.served = stamp
            start = time.process_time()
            try:
                boxes = await asyncio.to_thread(self.detector, rgb)
            except Exception as exc:  # noqa: BLE001 - isolate native/runtime and download failures
                self.pause(exc)
                break
            finally:
                self.credit -= time.process_time() - start
            if self.watches.get(sid) is watch:
                # A throttled inference can outlast the disconnect timeout
                # while newer video is arriving. Age the result separately.
                finished = ms()
                if finished - watch.received >= VISIBLE_MS:
                    self.retire(sid)
                elif finished - stamp < VISIBLE_MS:
                    if stamp >= watch.changed:
                        watch.clear = not boxes
                        if self.objects:
                            self.objects.sample(
                                sid, watch.mount, stamp, rgb, watch.changed, not boxes
                            )
                    ops.extend(watch.observe(sid, stamp, boxes, surfaces))
            break
        return ops
