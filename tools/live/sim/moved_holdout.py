"""Run after freezing the solver. Real CPU detector, local revision and room fixtures."""

import asyncio
import json
import math
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import cv2
import numpy as np

from change.__main__ import Receiver
from change.floor_pose import wrap, yaw
from change.objects import Objects
from change.people import People
from change.tiles import Tile
from change.view import Camera
from change.worker import delta, instant
from movers.detector import Detector
from sim.figures import Figure
from sim.moved import Trial, trial

# Read the actual web store on the far end of a local pipe. No network or database latency.
VIEWER = """
import {memory} from "./src/scene/store.ts";
import {createInterface} from "node:readline";
for await (const line of createInterface({input:process.stdin})) {
  const {model,packets,stamp}=JSON.parse(line);
  const viewer=memory();
  viewer.load({scene:{createdAt:new Date(0).toISOString(),version:1},
               elements:[model],events:[]});
  for(const packet of packets) if(!viewer.apply(packet)) throw Error("gap");
  const rows=viewer.at(stamp).elements;
  const seen=rows.find(e=>e.livePose && e.livePose.elementVersion===model.version &&
      "agent:model:"+e.livePose.key===model.id);
  console.log(JSON.stringify(seen??null));
}
"""


class Replay:
    def __init__(self, case: Trial, detector: Detector, plain: bool = False):
        self.case = case
        self.sid = str(uuid4())
        self.roster = [
            {"kind": "tapo", "bridge": True, "id": self.sid, "calibration": case.calibration}
        ]
        self.people = People(detector)
        self.receiver = Receiver(self.people)
        self.receiver.calibrate(self.roster)
        self.people.refill = 0
        self.rebuild(1, plain)

    def rebuild(self, version: int, plain: bool = False) -> None:
        shelf = self.case.surfaces[-1]
        distractor = Tile("agent:model:shelf", (shelf,)).element([])
        distractor.update(
            layer="agent/big",
            version=version,
            movable=True,
            box={"center": list(shelf.center), "size": list(shelf.size), "rotation": [0, 0, 0, 1]},
            footprint=shelf.vertices()[[0, 4, 5, 1]][:, [0, 2]].tolist(),
        )
        self.objects = Objects(
            (version, 1), [] if plain else [distractor, dict(self.case.model, version=version)]
        )
        self.objects.calibrate(self.roster)
        self.people.objects = self.objects

    async def feed(self, stamp: int, image: np.ndarray) -> list[dict]:
        self.receiver.receive(self.sid, image, stamp)
        clock = SimpleNamespace(monotonic=lambda: stamp / 1000, process_time=time.process_time)
        with patch("change.people.ms", lambda: stamp), patch("change.people.time", clock):
            await self.people.tick(self.case.surfaces)
        ops = self.objects.batch(stamp, self.case.surfaces)
        revisions = [
            {
                "version": i + 2,
                "effectiveAt": op.get("effectiveAt", instant(stamp)),
                "createdAt": instant(stamp),
                "eventId": str(uuid4()),
            }
            for i, op in enumerate(ops)
        ]
        self.objects.committed(ops, revisions)
        return [delta(op, rev) for op, rev in zip(ops, revisions, strict=True)]


async def moves(detector: Detector, viewer: subprocess.Popen[str]) -> None:
    assert viewer.stdin and viewer.stdout
    correct = abstained = plain = 0
    measurements = []
    for i in range(20):
        case = trial(47031, i)
        run = Replay(case, detector)
        scan = Replay(case, detector, True)
        seen = False
        elapsed = 0.0
        for j in range(-5, 11):
            stamp = 20000 + j * 500
            image = case.before if j < 0 else case.after
            start = time.perf_counter()
            packets = await run.feed(stamp, image)
            if packets:
                model = dict(case.model, createdAt=instant(0))
                print(
                    json.dumps({"model": model, "packets": packets, "stamp": stamp}),
                    file=viewer.stdin,
                    flush=True,
                )
                row = json.loads(viewer.stdout.readline())
                if row and row["livePose"]["state"] == "moved" and not seen:
                    seen = True
                    seconds = max(elapsed, j * 0.5) + time.perf_counter() - start
                    cm = math.dist(case.truth[:3], row["pose"][:3]) * 100
                    deg = abs(math.degrees(wrap(yaw(case.truth) - yaw(row["pose"]))))
                    measurements.append((seconds, cm, deg))
                    correct += int(0 <= seconds <= 5 and cm <= 5.08)
                    print(i, "s cm deg", round(seconds, 3), round(cm, 3), round(deg, 3), flush=True)
            elapsed = max(elapsed, j * 0.5) + time.perf_counter() - start if j >= 0 else 0
            plain += len(await scan.feed(stamp, image))
        if not seen:
            abstained += 1
            print(i, "abstain", flush=True)
    print("correct", correct, "abstain", abstained, "plain ops", plain, flush=True)
    if measurements:
        print("median/max s cm deg", np.percentile(measurements, [50, 100], axis=0), flush=True)


async def day(detector: Detector) -> None:
    # An hourly disturbance, sampled at 2 Hz around the change and recovery.
    # Skip quiet gaps on the scene clock. Rebuild the same geometry every 4 h.
    case = trial(61744, 8)
    run = Replay(case, detector)
    cal = case.calibration
    camera = Camera(cal["pose"], (*cal["intrinsics"][:2], 320, 180))
    false = observations = 0
    for hour in range(24):
        for j in range(24):
            stamp = 10000 + hour * 3600000 + j * 500
            image = case.before.copy()
            if 5 <= j < 15:
                if hour % 4 == 0:
                    Figure(image, camera, (-1.2 + (j - 5) * 0.25, 0, 0.75)).person((178, 100, 65))
                elif hour % 4 == 1:
                    image[60:310, 140:305] = [82, 103, 126]
                elif hour % 4 == 2:
                    image = cv2.convertScaleAbs(image, alpha=0.48, beta=7)
                elif j == 8:
                    run.rebuild(hour + 2)
            for packet in await run.feed(stamp, image):
                if packet["op"] == "upsert":
                    observations += 1
                    false += int(packet["element"]["livePose"]["state"] == "moved")
    print("day false moves", false, "upserts", observations)


def main() -> None:
    detector = Detector()
    with subprocess.Popen(
        ["node", "--experimental-strip-types", "--input-type=module", "-e", VIEWER],
        cwd=Path(__file__).resolve().parents[3] / "apps/web",
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as viewer:
        asyncio.run(moves(detector, viewer))
    asyncio.run(day(detector))


if __name__ == "__main__":
    cv2.setNumThreads(1)
    main()
