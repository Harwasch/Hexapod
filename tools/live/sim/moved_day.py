"""A full scene day at the production sampling limit, coalescing idle intervals only."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from math import pi, sin

import cv2
import numpy as np

from change.objects import REFRESH
from change.people import PERIOD
from sim.figures import Figure
from sim.moved_holdout import Replay
from sim.moved_stream import Room, Stream
from sim.moved_stress import Meter

DAY_SEED = 980000
SECOND_DAY_SEED = 1780000
SECOND = 1000 // PERIOD
HOUR = SECOND * 3600
END = 24 * HOUR


@dataclass
class Event:
    kind: str
    phase: float
    side: int


def calendar(seed: int, *, alternate: bool = False) -> dict[int, list[Event]]:
    rng = np.random.default_rng(seed)
    events: dict[int, list[Event]] = defaultdict(list)
    # Independent renewals can overlap. Each disturbance has its own duration.
    for kind, low, high, duration in (
        ("walk", 120, 360, 5),
        ("pet", 500, 1750, 4),
        ("curtain", 800, 2300, 7),
        ("tv", 400, 1200, 9),
        ("lights", 2400, 6100, 0.5),
        ("build", 9500, 18000, 0.5),
    ):
        tick = 0
        while True:
            interval = int(rng.integers(low * SECOND, high * SECOND))
            if alternate and kind in ("walk", "pet"):
                # Busier around meals, quieter at night.
                hour = tick // HOUR
                factor = (
                    0.55
                    if hour in (7, 8, 12, 13, 18, 19)
                    else 1.45
                    if hour < 6 or hour >= 22
                    else 1.0
                )
                interval = round(interval * factor)
            tick += interval
            if tick >= END:
                break
            if kind == "tv" and not 7 * HOUR <= tick < 23 * HOUR:
                continue
            side = int(rng.choice([-1, 1]))
            length = max(1, round(duration * SECOND * rng.uniform(0.78, 1.22)))
            for j in range(length):
                if tick + j < END:
                    events[tick + j].append(Event(kind, j / length, side))
    return events


def background(room: Room, t: float, lights: bool, events: list[Event]) -> tuple[np.ndarray, bool]:
    image = room.before.copy()
    hour = t / 3600
    day = 6 <= hour < 19
    if day:
        # A shaft of sunlight crossing the floor and the seat, with soft edges.
        x = round(-130 + 900 * (hour - 6) / 13)
        patch = np.zeros((360, 640), np.uint8)
        cv2.fillConvexPoly(
            patch, np.array([[x, 123], [x + 105, 123], [x + 40, 334], [x - 65, 334]]), 53
        )
        image = cv2.add(image, cv2.cvtColor(cv2.blur(patch, (31, 31)), cv2.COLOR_GRAY2RGB))
    tv = (32, 35, 47)
    edge = 53
    for e in events:
        if e.kind == "tv":
            tv = (
                int(132 + 107 * sin(4 * t)),
                int(117 + 77 * sin(3 * t)),
                int(124 + 96 * sin(2 * t)),
            )
        if e.kind == "curtain":
            edge += int(42 * sin(pi * e.phase) * (1 + 0.2 * sin(7 * t)))
    cv2.rectangle(image, (477, 58), (593, 121), tv, -1)
    cv2.rectangle(image, (0, 0), (edge, 214), (104, 113, 126), -1)
    for e in events:
        path = e.side * (e.phase - 0.5) * 5.4
        if e.kind == "walk":
            Figure(image, room.camera, (path, 0, 0.79)).person(
                (142, 88, 66), stride=0.16 * sin(8 * t)
            )
        if e.kind == "pet":
            Figure(image, room.camera, (path, 0, 0.92)).pet(e.side == 1)
    return cv2.convertScaleAbs(image, alpha=1.08 if lights else 0.78), not (day or lights)


async def day(*, alternate: bool = False) -> None:
    seed = SECOND_DAY_SEED if alternate else DAY_SEED
    room = Room(seed, 0, "static", alternate=alternate)
    meter = Meter()
    replay = Replay(room.case, meter.nano)
    replay.people.detector = meter
    stream = Stream(seed + 1)
    events = calendar(seed + 2, alternate=alternate)
    lights = False
    counts: Counter = Counter()
    last = -END
    for tick in range(END):
        active = events.get(tick, [])
        for e in active:
            if e.phase == 0:
                counts[e.kind] += 1
                if e.kind == "lights":
                    lights = not lights
                if e.kind == "build":
                    replay.rebuild(1 + counts["build"])
        stamp = 10000 + tick * PERIOD
        watch = replay.people.watches[replay.sid]
        pair = replay.objects.views.get(replay.sid)
        # Refill on the scene clock. Never jump over a pending wake, confirmation,
        # occupancy retry, track expiry, background refresh or day/night boundary.
        pending = (
            watch.awake
            or watch.gate.tail
            or watch.tracks.active
            or stamp - watch.changed <= 3000
            or not pair
            or pair.first
            or not pair.before
            or pair.busy
            or stamp - pair.before.stamp >= REFRESH
        )
        if (
            not active
            and not pending
            and tick - last < 20 * SECOND
            and tick not in (6 * HOUR, 19 * HOUR, END - 1)
        ):
            counts["omitted"] += 1
            continue
        if tick - last > 1:
            counts["idle_samples"] += 1
        last = tick
        t = tick / SECOND
        rgb, ir = background(room, t, lights, active)
        counts["ir"] += int(ir)
        image = stream.sample(rgb, t, ir)
        for packet in await replay.feed(stamp, image):
            if packet["op"] == "upsert":
                state = packet["element"]["livePose"]["state"]
                counts[state] += 1
                if state == "moved":
                    print("false move", t, packet["element"]["livePose"]["key"], flush=True)
        assert replay.people.retry_at == 0
        if tick // HOUR >= counts["hours"] + 1 or tick == END - 1:
            counts["hours"] = (tick + 1) // HOUR
            print("day", round(t / 3600, 2), stream.frames, meter.calls, dict(counts), flush=True)
    assert stream.frames + counts["omitted"] == END
    print("day total", stream.frames, meter.calls, meter.occupied, dict(counts), flush=True)
