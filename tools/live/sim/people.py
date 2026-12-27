"""Held-out simulation. Run with python -m sim.people. No image or video files."""

import asyncio
import json
import time
from dataclasses import dataclass, field
from unittest.mock import patch

import cv2
import numpy as np
from scipy.optimize import linear_sum_assignment  # type: ignore[import-untyped]

from change.__main__ import Receiver
from change.geometry import render
from change.people import People
from change.view import Camera
from change.worker import delta, instant
from movers.detector import Detection, Detector
from sim.figures import Figure
from sim.reality import baseline
from sim.room import look

SCENES = ("standing", "seated", "lying", "cat", "dog", "crossing", "night", "light", "tv")
TRIALS = ((360, (-0.37, 2.08, 2.6)), (720, (0.43, 1.64, 2.68)))
TRUTH = dict[str, tuple[str, np.ndarray]]


def frame(
    scene: str, i: int, background: np.ndarray, camera: Camera, rng: np.random.Generator
) -> tuple[np.ndarray, TRUTH]:
    rgb = background.copy()
    truth: TRUTH = {}
    t = i / 11
    if scene == "night":
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        noise = rng.normal(0, 7, gray.shape)
        return np.repeat(
            np.clip(gray * 0.68 + noise, 0, 255).astype(np.uint8)[:, :, None], 3, axis=2
        ), truth
    if scene == "light":
        return cv2.convertScaleAbs(rgb, alpha=(1.0, 0.52, 1.25, 0.88)[i // 12]), truth
    if scene == "tv":
        # Moving picture bounded by a dark bezel on a stand. Its people have
        # no physical ground contacts in the room.
        h, w = rgb.shape[:2]
        cv2.rectangle(rgb, (w * 47 // 100, h // 2), (w * 53 // 100, 4 * h // 5), (20, 20, 20), -1)
        cv2.rectangle(
            rgb, (w // 4 - 4, h // 5 - 4), (w * 3 // 4 + 4, h * 7 // 10 + 4), (9, 8, 9), -1
        )
        screen = background.copy()
        Figure(screen, camera, (t - 0.5, 0, -0.4)).person((201, 146, 60))
        rgb[h // 5 : 7 * h // 10, w // 4 : 3 * w // 4] = cv2.resize(screen, (w // 2, h // 2))
        return rgb, truth
    x = -1.36 + 2.72 * t
    if scene == "crossing":
        xyz = (-x, 0.0, -0.92)
        truth["second"] = ("person", np.array(xyz))
        Figure(rgb, camera, xyz, scale=0.94).person((207, 121, 37), stride=0.04 * np.cos(i))
    if scene in ("seated", "lying"):
        x = 0.47
    pos = (x, 0.0, -0.31)
    f = Figure(rgb, camera, pos, lying=scene == "lying", scale=0.86 if scene == "cat" else 1.02)
    if scene in ("cat", "dog"):
        f.pet(scene == "cat")
        truth["first"] = ("pet", np.array(pos))
    else:
        f.person((44, 92, 164), seated=scene == "seated", stride=0.03 * np.sin(i))
        truth["first"] = ("person", np.array(pos))
    return rgb, truth


@dataclass
class Score:
    errors: list[float] = field(default_factory=list)
    fp: int = 0
    fn: int = 0
    switches: int = 0
    calls: int = 0
    frames: int = 0

    def score(self, truth: TRUTH, active: dict[str, dict], previous: dict[str, str]) -> None:
        self.frames += 1
        cost = np.full((len(truth), len(active)), 1e6)
        for i, (kind, xyz) in enumerate(truth.values()):
            for j, e in enumerate(active.values()):
                error = np.linalg.norm(e["pose"][:3] - xyz)
                if kind == e["class"] and error <= 0.75:
                    cost[i, j] = error
        hits = 0
        for a, b in zip(*linear_sum_assignment(cost), strict=True):
            if cost[a, b] > 0.75:
                continue
            hits += 1
            key, track = list(truth)[a], list(active)[b]
            self.switches += int(previous.get(key, track) != track)
            previous[key] = track
            self.errors.append(float(cost[a, b]) * 100)
        self.fp += len(active) - hits
        self.fn += len(truth) - hits


def percentiles(values: list[float]) -> list:
    return np.round(np.percentile(values, [50, 95]), 2).tolist() if values else []


async def evaluate(detector: Detector) -> dict[str, Score]:
    scores = {scene: Score() for scene in SCENES}
    surfaces = [b for t in baseline() for b in t.parts if b.name != "rug"]
    latency: list[float] = []
    idle: list[float] = []
    busy: list[float] = []
    for height, eye in TRIALS:
        k = (height * 1.22, height * 1.22, height * 8 / 9, height / 2)
        pose = look(eye, (0.0, 0.82, -0.55))
        camera = Camera(pose, k)
        background = render(surfaces, pose, height, intrinsics=k)[0]
        for scene, score in scores.items():
            rng = np.random.default_rng(312 + height)
            active: dict[str, dict] = {}
            previous: dict[str, str] = {}

            def detect(rgb: np.ndarray, stats: Score = score) -> list[Detection]:
                stats.calls += 1
                return detector(rgb)

            people = People(detect)
            receiver = Receiver(people)
            cal = {
                "pose": pose,
                "resolution": [background.shape[1], height],
                "quality": 1.0,
                "intrinsics": [k[0], k[1], k[2] - 0.5, k[3] - 0.5],
                "registration": "registered",
            }
            receiver.calibrate([{"id": "sim", "kind": "tapo", "bridge": True, "calibration": cal}])
            count = {"night": 480, "light": 48}.get(scene, 12)
            for i in range(count):
                image, truth = frame(scene, i, background, camera, rng)
                now = 1000 + i * (60000 if scene == "night" else 500)
                before = score.calls
                with patch("change.people.ms", lambda stamp=now: stamp):
                    start = time.perf_counter()
                    cpu = time.process_time()
                    receiver.receive("sim", image, now)
                    ops = await people.tick(surfaces)
                    for version, op in enumerate(ops):
                        rev = {
                            "version": version + 1,
                            "createdAt": instant(now),
                            "effectiveAt": instant(now),
                            "eventId": "sim",
                        }
                        wire = json.loads(json.dumps(delta(op, rev)))
                        if wire["op"] == "upsert":
                            e = wire["element"]
                            active[e["id"]] = e
                        if wire["op"] == "remove":
                            active.pop(wire["id"], None)
                    if ops:
                        latency.append((time.perf_counter() - start) * 1000)
                    (idle if before == score.calls else busy).append(
                        (time.process_time() - cpu) * 1000
                    )
                score.score(truth, active, previous)
    for scene, score in scores.items():
        print(
            scene,
            score.frames,
            score.calls,
            len(score.errors),
            score.fp,
            score.fn,
            score.switches,
            percentiles(score.errors),
        )
    print(
        "all cm",
        percentiles([v for s in scores.values() for v in s.errors]),
        "event ms",
        percentiles(latency),
        "cpu ms idle/busy",
        percentiles(idle),
        percentiles(busy),
    )
    return scores


if __name__ == "__main__":
    asyncio.run(evaluate(Detector()))
