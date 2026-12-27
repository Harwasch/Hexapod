"""Noisy replays. moves and day are development. Reserve moves2 and day2 for evaluation."""

import argparse
import asyncio
import json
import math
import multiprocessing as mp
import os
import signal
import subprocess
import time
from collections import Counter
from multiprocessing.connection import Connection
from pathlib import Path
from uuid import uuid4

import cv2
import numpy as np

from change.floor_pose import wrap, yaw
from change.objects import Objects
from change.people import PERIOD
from change.worker import delta, instant
from link import ms
from movers.detector import Detection, Detector
from sim.moved_holdout import Replay
from sim.moved_stream import FPS, SCENARIOS, Room, Stream

# Each case has a new scene. Keep one actual store through all commits of that scene.
VIEWER = """
import {memory} from "./src/scene/store.ts";
import {createInterface} from "node:readline";
let viewer;
for await (const line of createInterface({input:process.stdin})) {
  const {models,packets}=JSON.parse(line);
  if(models){
    viewer=memory();
    viewer.load({scene:{createdAt:new Date(0).toISOString(),version:1},
                 elements:models,events:[]});
  }
  for(const p of packets) if(!viewer.apply(p)) throw Error("revision gap");
  const rows=viewer.at(Infinity).elements;
  console.log(JSON.stringify(rows.filter(e=>e.livePose && packets.some(p=>p.version===e.version)
    && rows.some(m=>m.version===e.livePose.elementVersion && m.id==="agent:model:"+e.livePose.key))));
}
"""
LEAD, TAIL = 12, 20
MOVE_SEED = 940000
SECOND_MOVE_SEED = 1640000
DEV_SEED = 32000


class Meter:
    def __init__(self) -> None:
        self.nano = Detector()
        self.calls = self.occupied = 0
        self.timings: list[tuple[float, float]] = []

    def __call__(self, image: np.ndarray) -> list[Detection]:
        cpu, wall = time.process_time(), time.monotonic()
        boxes = self.nano(image)
        self.timings.append((time.process_time() - cpu, time.monotonic() - wall))
        self.calls += 1
        self.occupied += bool(boxes)
        return boxes


def receive(viewer: subprocess.Popen[str], **data: list[dict]) -> list[dict]:
    assert viewer.stdin and viewer.stdout
    print(json.dumps(data), file=viewer.stdin, flush=True)
    return json.loads(viewer.stdout.readline())


async def watch(
    room: Room,
    frames: list[np.ndarray],
    meter: Meter,
    viewer: subprocess.Popen[str],
    sustained: bool,
    pipe: Connection,
) -> dict:
    replay = Replay(room.case, meter.nano)
    people = replay.people
    people.detector = meter
    models = [dict(item.model, createdAt=instant(0)) for item in room.items]
    models.append(dict(replay.objects.objects["shelf"], createdAt=instant(0)))
    objects = Objects((1, 1), models)
    objects.calibrate(replay.roster)
    people.objects = objects
    receive(viewer, models=models, packets=[])
    if sustained:
        pipe.send(True)
        pipe.recv()
    people.credit = -0.29 if sustained else 5
    calls, occupied = meter.calls, meter.occupied
    version = 1
    events = []
    sent = 0
    lost = False
    original = room.case.calibration
    people.refill = start = time.monotonic()
    settle = start + LEAD
    cpu = time.process_time()

    async def video() -> None:
        nonlocal sent, lost
        # A live source does not queue old samples behind a busy detector.
        while True:
            await asyncio.sleep(max(0, start + sent / FPS - time.monotonic()))
            n = max(sent, int((time.monotonic() - start) * FPS))
            if n >= len(frames):
                return
            t = n / FPS - LEAD
            uncertain = room.kind == "lost" and -3 <= t < 3
            if uncertain != lost:
                lost = uncertain
                replay.roster[0]["calibration"] = dict(
                    original,
                    registration="lost" if lost else "registered",
                    version=2 if lost else 3,
                )
                replay.receiver.calibrate(replay.roster)
                objects.calibrate(replay.roster)
            replay.receiver.receive(replay.sid, frames[n], ms())
            sent = n + 1

    pump = asyncio.create_task(video())
    while time.monotonic() < settle + TAIL:
        await asyncio.sleep(0.02)
        await people.tick(room.case.surfaces)
        ops = await asyncio.to_thread(objects.batch, ms(), room.case.surfaces)
        if not ops:
            continue
        revisions = []
        for op in ops:
            version += 1
            stamp = instant(ms())
            revisions.append(
                {
                    "version": version,
                    "createdAt": stamp,
                    "effectiveAt": op.get("effectiveAt", stamp),
                    "eventId": str(uuid4()),
                }
            )
        objects.committed(ops, revisions)
        packets = [delta(op, rev) for op, rev in zip(ops, revisions, strict=True)]
        rows = receive(viewer, packets=packets)
        latency = time.monotonic() - settle
        for row in rows:
            if row["livePose"]["state"] == "moved":
                events.append((latency, row))
    await pump
    elapsed = time.monotonic() - start
    used = time.process_time() - cpu
    if sustained:
        pipe.send(False)
        pipe.recv()
    assert people.retry_at == 0
    return {
        "events": events,
        "calls": meter.calls - calls,
        "occupied": meter.occupied - occupied,
        "elapsed": elapsed,
        "cpu": used,
    }


def score(room: Room, events: list[tuple[float, dict]]) -> tuple[Counter, list[list[float]]]:
    # First report per target. An early or wrong estimate cannot be rescued by a retry.
    wanted = (
        {}
        if room.kind.startswith("jitter")
        else {item.model["id"]: item.end for item in room.items}
    )
    counts: Counter = Counter(targets=len(wanted))
    errors = []
    for latency, row in events:
        truth = wanted.pop("agent:model:" + row["livePose"]["key"], None)
        if truth is None:
            counts["extra"] += 1
            continue
        cm = 100 * math.dist(truth[:3], row["pose"][:3])
        angle = abs(math.degrees(wrap(yaw(truth) - yaw(row["pose"]))))
        errors.append([latency, cm, angle])
        counts["correct"] += int(0 <= latency <= 5 and cm <= 5.08)
        counts["late"] += int(latency > 5)
        counts["early"] += int(latency < 0)
        counts["outside"] += int(cm > 5.08)
    counts["abstain"] += len(wanted)
    return counts, errors


async def moves(pipe: Connection, mode_name: str, viewer: subprocess.Popen[str]) -> None:
    meter = Meter()
    meter(np.zeros((360, 640, 3), np.uint8))
    totals: dict[str, Counter] = {"burst": Counter(), "sustained": Counter()}
    metrics: dict[str, list[list[float]]] = {mode: [] for mode in totals}
    times: dict[str, list[tuple[float, float]]] = {mode: [] for mode in totals}
    smoke = mode_name == "smoke"
    alternate = mode_name == "moves2"
    seed = DEV_SEED if smoke else SECOND_MOVE_SEED if alternate else MOVE_SEED
    plain = frames_seen = bits = 0
    for i, kind in enumerate(("carry",) if smoke else SCENARIOS):
        room = Room(seed, i, kind, alternate=alternate)
        stream = Stream(seed + 3000 + i)
        frames = []
        for n in range((LEAD + TAIL) * FPS):
            t = n / FPS - LEAD
            frames.append(stream.sample(room.draw(t), t, kind.startswith("ir")))
        frames_seen += len(frames)
        bits += stream.bits
        for mode, totals_for_mode in totals.items():
            meter.timings.clear()
            observed = await watch(room, frames, meter, viewer, mode == "sustained", pipe)
            times[mode].extend(meter.timings)
            counts, errors = score(room, observed.pop("events"))
            totals_for_mode.update(counts)
            totals_for_mode.update(observed)
            metrics[mode].extend(errors)
            print(i, kind, mode, dict(counts), np.round(errors, 3).tolist(), observed, flush=True)
        # Identical decoded samples, no agent model. Feed every eligible trigger interval.
        scan = Replay(room.case, meter.nano, True)
        for n in range(0, len(frames), FPS * PERIOD // 1000):
            plain += len(await scan.feed(10000 + n * 1000 // FPS, frames[n]))
        assert scan.people.retry_at == 0
        del frames
    print("video", frames_seen, "kbps", bits * FPS / frames_seen / 1000, "plain ops", plain)
    for mode, counts in totals.items():
        print(mode, dict(counts))
        print("Nano median/p95 CPU and wall s", np.percentile(times[mode], [50, 95], axis=0))
        if metrics[mode]:
            print("median/max s cm deg", np.percentile(metrics[mode], [50, 100], axis=0))


def run(pipe: Connection, mode: str) -> None:
    cv2.setNumThreads(1)
    with subprocess.Popen(
        ["node", "--experimental-strip-types", "--input-type=module", "-e", VIEWER],
        cwd=Path(__file__).resolve().parents[3] / "apps/web",
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as viewer:
        asyncio.run(moves(pipe, mode, viewer))
    pipe.send(None)


def governed(mode: str) -> None:
    """Linux aggregate CPU clock includes both ONNX threads. The viewer is outside the cap."""
    ctx = mp.get_context("spawn")
    parent, child = ctx.Pipe()
    worker = ctx.Process(target=run, args=(child, mode))
    worker.start()
    child.close()
    pid = worker.pid
    assert pid
    # Linux dynamic clock ID for the process CPU clock (CPUCLOCK_SCHED).
    clock = (~pid << 3) | 2
    try:
        while True:
            enabled = parent.recv()
            if enabled is None:
                break
            parent.send(None)
            while enabled and not parent.poll():
                deadline = time.monotonic() + 0.080
                limit = time.clock_gettime(clock) + 0.020
                while time.monotonic() < deadline and not parent.poll():
                    if time.clock_gettime(clock) >= limit:
                        os.kill(pid, signal.SIGSTOP)
                        try:
                            time.sleep(max(0, deadline - time.monotonic()))
                        finally:
                            os.kill(pid, signal.SIGCONT)
                        break
                    time.sleep(0.0005)
    finally:
        worker.join()
    assert worker.exitcode == 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("smoke", "moves", "day", "moves2", "day2"))
    mode = parser.parse_args().mode
    if mode in ("day", "day2"):
        from sim.moved_day import day

        cv2.setNumThreads(1)
        asyncio.run(day(alternate=mode == "day2"))
    else:
        governed(mode)
