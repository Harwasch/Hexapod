"""Short-lived, per-mount clear views. Only geometry leaves this worker."""

from dataclasses import dataclass
from datetime import datetime
from math import cos, dist, sin

import cv2
import numpy as np

from change.floor_pose import POSITION_JITTER, TURN_JITTER, Fit, monochrome, solve, wrap, yaw
from change.geometry import Box
from change.worker import Message, event, instant, upsert
from movers.single import Mount, different

MODEL = "agent:model:"
LIVE = "live-object:"
SETTLE = 1000
REFRESH = 60000


def eligible(row: Message) -> bool:
    return bool(
        row["id"].startswith(MODEL)
        and row["layer"] in ("agent/small", "agent/big", "agent/movers")
        and row.get("box")
        and min(row["box"]["size"]) > 0
        and row.get("footprint")
        and row.get("parts")
        and not row.get("hidden")
        and row.get("movable") is not False
        and not row.get("hinge")
        and not row["id"][len(MODEL) :].lower().startswith("seen-")
        and row["class"].lower() not in ("person", "pet", "live-people", "entered", "lost")
    )


@dataclass
class View:
    stamp: int
    image: np.ndarray


@dataclass
class Pair:
    mount: Mount
    version: int
    before: View | None = None
    first: View | None = None
    settled: View | None = None
    busy: bool = True
    blocked_until: int = -1

    def sample(self, stamp: int, rgb: np.ndarray, changed: int, clear: bool) -> None:
        self.busy = True
        if not clear:
            self.blocked_until = stamp + 3000
            self.first = self.settled = None
            return
        h, w = rgb.shape[:2]
        view = View(
            stamp, cv2.resize(rgb, (640, max(1, round(640 * h / w))), interpolation=cv2.INTER_AREA)
        )
        if self.first is None or self.first.stamp < changed:
            self.first = view
            self.settled = None
        elif stamp - self.first.stamp >= SETTLE:

            def gray(image: np.ndarray) -> np.ndarray:
                return cv2.cvtColor(
                    cv2.resize(image, (96, 54), interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2GRAY
                )

            if different(
                gray(self.first.image), gray(view.image), low_contrast=monochrome(view.image)
            ):
                self.first = view
                self.settled = None
                return
            self.busy = False
            self.settled = view


def bounds(pose: list[float], box: Message) -> list[float]:
    x, y, z = pose[:3]
    w, h, d = box["size"]
    c, s = abs(cos(yaw(pose))), abs(sin(yaw(pose)))
    dx, dz = (w * c + d * s) / 2, (w * s + d * c) / 2
    return [x - dx, y - h / 2, z - dz, x + dx, y + h / 2, z + dz]


class Objects:
    def __init__(self, grant: tuple[int, int], rows: list[Message]):
        self.grant = grant
        self.objects = {e["id"][len(MODEL) :]: e for e in rows if eligible(e)}
        self.live = {
            e["livePose"]["key"]: e
            for e in rows
            if e.get("livePose")
            and e["livePose"]["key"] in self.objects
            and self.objects[e["livePose"]["key"]]["version"] == e["livePose"]["elementVersion"]
        }
        self.views: dict[str, Pair] = {}
        self.versions: dict[str, int] = {}
        self.last = -1

    def calibrate(self, roster: list[Message]) -> None:
        self.versions = {
            r["id"]: c["version"]
            for r in roster
            if (c := r.get("calibration"))
            and c.get("version")
            and Mount.read(c)
            and not r.get("simulated")
            and (r["kind"] == "browser" or (r["kind"] == "tapo" and r.get("bridge")))
        }
        for sid, pair in list(self.views.items()):
            if self.versions.get(sid) != pair.version:
                del self.views[sid]

    def wake(self, sid: str, stamp: int, changed: int) -> bool:
        if not self.objects or sid not in self.versions:
            return False
        pair = self.views.get(sid)
        if not pair:
            return True
        if pair.before and stamp - pair.before.stamp > 2 * REFRESH:
            pair.before = None
        if not pair.first and stamp < pair.blocked_until:
            return False
        if pair.first and pair.first.stamp < changed:
            pair.first = pair.settled = None
            pair.busy = True
        if pair.first:
            if not pair.before and not pair.settled and stamp - pair.first.stamp >= SETTLE:
                # The source was detector-clear and the trigger stayed quiet.
                # No claim can use this frame until two further clear passes.
                pair.before, pair.first = pair.first, None
                pair.busy = False
                return False
            return not pair.settled and stamp - pair.first.stamp >= SETTLE
        return (
            not pair.before or stamp - pair.before.stamp >= REFRESH or pair.before.stamp < changed
        )

    def sample(
        self, sid: str, mount: Mount, stamp: int, rgb: np.ndarray, changed: int, clear: bool
    ) -> None:
        if sid in self.versions and self.objects:
            pair = self.views.setdefault(sid, Pair(mount, self.versions[sid]))
            pair.sample(stamp, rgb, changed, clear)

    def unsure(self, key: str, now: int) -> list[Message]:
        old = self.live.get(key)
        if not old or old["livePose"]["state"] == "unsure":
            return []
        live = dict(old["livePose"], state="unsure", confidence=0, agentVersion=self.grant[0])
        return self.write(key, now, live, old["pose"], old["pose"], old["evidenceRefs"])

    def write(
        self,
        key: str,
        stamp: int,
        live: Message,
        previous: list[float],
        pose: list[float],
        refs: list[str],
    ) -> list[Message]:
        old = self.live.get(key)
        state = live["state"]
        element = {
            "id": LIVE + key,
            "layer": "live-objects",
            "class": self.objects[key]["class"],
            "source": "live-object",
            "pose": pose,
            "bounds": bounds(pose, live["box"]),
            "evidenceRefs": refs,
            "livePose": live,
            "provenance": "unknown" if state == "unsure" else "inferred",
        }
        ops = [dict(upsert(element, stamp), expectedVersion=old["version"] if old else 0)]
        if not old or state != "observed" or old["livePose"]["state"] == "unsure":
            ops.append(
                event(
                    "object-pose",
                    LIVE + key,
                    stamp,
                    source="live-object",
                    state=state,
                    previous=previous,
                    current=pose,
                    evidenceRefs=refs,
                )
            )
        return ops

    def compare(self, key: str, floors: list[Box], now: int) -> list[Message]:
        obj = self.objects[key]
        old = self.live.get(key)
        box = obj["box"]
        pose = old["pose"] if old else box["center"] + box["rotation"]
        votes: list[tuple[Fit, str, Pair]] = []
        for sid, pair in list(self.views.items()):
            if (
                not pair.before
                or not pair.settled
                or pair.settled.stamp - pair.before.stamp > 2 * REFRESH
            ):
                continue
            fit = solve(obj, pose, pair.mount, floors, pair.before.image, pair.settled.image)
            if fit and monochrome(pair.settled.image):
                # Lost chroma makes a similar shadow a plausible alternative.
                # Demand agreement on both independently clear frames.
                if not pair.first:
                    continue
                first = solve(obj, pose, pair.mount, floors, pair.before.image, pair.first.image)
                if (
                    not first
                    or dist(first.pose[:3], fit.pose[:3]) > POSITION_JITTER
                    or abs(wrap(yaw(first.pose) - yaw(fit.pose))) > TURN_JITTER
                ):
                    continue
            if fit:
                votes.append((fit, sid, pair))
        if not votes:
            return self.unsure(key, now)
        best, sid, pair = max(votes, key=lambda vote: vote[0].score)
        if any(
            dist(v.pose[:3], best.pose[:3]) > POSITION_JITTER
            or abs(wrap(yaw(v.pose) - yaw(best.pose))) > TURN_JITTER
            for v, _, _ in votes
        ):
            return self.unsure(key, now)
        assert pair.before and pair.first and pair.settled
        stamp = pair.settled.stamp
        moved = best.pose != pose
        if not moved:
            if not old and obj.get("movable") is None:
                return []
            if (
                old
                and old["livePose"]["state"] != "unsure"
                and stamp - 1000 * datetime.fromisoformat(old["livePose"]["lastSeen"]).timestamp()
                < 3600000
            ):
                return []
        # Before shows the empty destination and occupied source. First clear
        # arrival and settled confirmation are independent detector samples.
        refs = [f"{sid}:{v.stamp}" for v in (pair.before, pair.first, pair.settled)]
        live = {
            "key": key,
            "agentVersion": self.grant[0],
            "elementVersion": obj["version"],
            "box": box,
            "state": "moved" if moved else "observed",
            "since": instant(stamp) if moved or not old else old["livePose"]["since"],
            "lastSeen": instant(stamp),
            # Uniform beta prior, 20 correct centre/key matches on development.
            "confidence": 21 / 22,
            "calibrationVersion": pair.version,
            "solverVersion": "floor-v1",
        }
        return self.write(key, stamp, live, pose, best.pose, refs)

    def batch(self, now: int, floors: list[Box]) -> list[Message]:
        if self.last >= 0 and now - self.last < 1000:
            return []
        ops: list[Message] = []
        ready = any(p.settled for p in self.views.values()) and not any(
            p.busy for p in self.views.values()
        )
        for key in self.objects:
            old = self.live.get(key)
            if (
                old
                and self.versions.get(old["evidenceRefs"][0].split(":")[0])
                != old["livePose"]["calibrationVersion"]
                and old["livePose"]["state"] != "unsure"
            ):
                ops.extend(self.unsure(key, now))
            elif ready and any(p.before and p.settled for p in self.views.values()):
                ops.extend(self.compare(key, floors, now))
            if len(ops) >= 127:
                break
        if ready:
            for pair in self.views.values():
                if pair.settled:
                    pair.before = pair.settled
                    pair.first = pair.settled = None
        if ops:
            self.last = now
        return ops

    def committed(self, ops: list[Message], revisions: list[Message]) -> None:
        for op, rev in zip(ops, revisions, strict=True):
            if item := op.get("element"):
                self.live[item["livePose"]["key"]] = dict(item, version=rev["version"])
