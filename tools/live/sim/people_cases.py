"""Additional held-out single-camera cases. No saved frames or real inputs."""

import asyncio
import time
from unittest.mock import patch

import cv2
import numpy as np

from change.__main__ import Receiver
from change.geometry import Box, render
from change.people import People
from change.view import Camera
from change.worker import delta, instant
from movers.detector import Detection, Detector
from movers.single import Mount
from sim.figures import Figure
from sim.reality import baseline
from sim.room import look

# Heights, eyes and shirt differ from development and the original holdout.
VIEWS = ((360, (1.67, 1.96, 2.71)), (720, (-1.52, 2.15, 2.67)))
SHIRT = (51, 138, 87)
ROOM = [b for t in baseline() for b in t.parts]


def pictures(detector: Detector, camera: Camera, cal: dict, height: int) -> None:
    """Count individual placed detections independent of the gate and gap handling."""
    mount = Mount.read(cal)
    assert mount is not None
    for name, z, bottom, scale, width in (
        ("tv", -0.54, 0.56, 0.58, 2.12),
        ("poster", -1.1, 0.32, 0.82, 0.98),
        ("photo", -0.45, 0.74, 0.41, 0.74),
        ("mirror", -0.97, 0.0, 1.0, 2.4),
    ):
        span = 1.82 * scale + 0.12
        y = bottom + span / 2 - 0.06
        boxes = [
            *ROOM,
            Box(name, (0, y, z - 0.03), (width, span, 0.04), 0x231F29),
            Box(name, (0, y, z), (width - 0.06, span - 0.06, 0.02), 0xBCC5C9),
        ]
        bg = render(boxes, camera.pose, height, intrinsics=camera.intrinsics)[0]
        fp = hits = raw = 0
        for x in np.linspace(-0.12, 0.12, 6):
            image = bg.copy()
            real = (x, 0.0, 0.18)
            if name == "mirror":
                # Virtual image behind the mirror, plus the directly seen subject.
                Figure(image, camera, (x, 0, 2 * z - real[2])).person(SHIRT)
                Figure(image, camera, real).person(SHIRT)
            else:
                Figure(image, camera, (x, bottom, z), scale=scale).person(SHIRT)
            matched = False
            for d in detector(image):
                if d.kind != "person":
                    continue
                raw += 1
                point = mount.place(d, boxes)
                if point is None:
                    continue
                if name == "mirror" and not matched and np.linalg.norm(point - real) <= 0.75:
                    hits += 1
                    matched = True
                else:
                    fp += 1
        print(height, name, "6 frames, raw/direct/false", raw, hits, fp)


async def changes(detector: Detector, camera: Camera, cal: dict, height: int) -> None:
    def draw(boxes: list[Box]) -> np.ndarray:
        return render(boxes, camera.pose, height, intrinsics=camera.intrinsics)[0]

    base = draw(ROOM)
    for case, other in (
        ("parcel", draw([*ROOM, Box("parcel", (0, 0.26, -0.34), (0.65, 0.5, 0.5), 0x8B542F)])),
        ("chair gone", draw([b for b in ROOM if b.name != "chair"])),
        ("dim", cv2.convertScaleAbs(base, alpha=0.43)),
        ("bright", cv2.convertScaleAbs(base, alpha=1.38, beta=9)),
        ("pass", base),
    ):
        calls = 0

        def detect(rgb: np.ndarray) -> list[Detection]:
            nonlocal calls
            calls += 1
            return detector(rgb)

        people = People(detect)
        receiver = Receiver(people)
        receiver.calibrate([{"id": "fixture", "kind": "tapo", "bridge": True, "calibration": cal}])
        events = []
        for i in range(-10, 22):
            rgb = base if i < 0 else other
            if case == "pass" and 0 <= i < 8:
                rgb = base.copy()
                Figure(rgb, camera, (-1.28 + 0.37 * i, 0, -0.42)).person(SHIRT)
            stamp = 20000 + i * 500
            if not i:
                calls = 0
            with patch("change.people.ms", lambda t=stamp: t):
                start = time.perf_counter()
                receiver.receive("fixture", rgb, stamp)
                for op in await people.tick(ROOM):
                    if op["op"] == "event":
                        rev = {
                            "version": 1,
                            "effectiveAt": instant(stamp),
                            "createdAt": instant(stamp),
                            "eventId": "fixture",
                        }
                        kind = delta(op, rev)["event"]["kind"]
                        events.append((kind, i * 500 + round((time.perf_counter() - start) * 1000)))
        print(height, case, "calls, events (ms from onset)", calls, events)


async def main() -> None:
    detector = Detector()
    for height, eye in VIEWS:
        w = height * 16 // 9
        pose = look(eye, (0.0, 0.96, -0.38))
        f = height * 1.14
        camera = Camera(pose, (f, f, w / 2, height / 2))
        cal = {
            "pose": pose,
            "intrinsics": [f, f, w / 2 - 0.5, height / 2 - 0.5],
            "resolution": [w, height],
            "registration": "registered",
            "quality": 1.0,
        }
        pictures(detector, camera, cal, height)
        await changes(detector, camera, cal, height)


if __name__ == "__main__":
    asyncio.run(main())
