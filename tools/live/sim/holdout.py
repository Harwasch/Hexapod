"""Sealed hard-mount evaluation. Run explicitly after development, never during tuning."""

from collections.abc import Iterator
from dataclasses import dataclass, replace

import cv2
import numpy as np

from buildup.places import unpack
from register.automatic import locate, reference
from register.burst import Burst
from register.solve import errors, gray
from sim.mounts import CONDITIONS, LENSES, Error
from sim.room import BASE, Box, look
from sim.tapo import baseline, camera_view, scan_frames

# Each room has a distinct layout, textures, depth returns, camera poses and noise.
ROOMS = ((84371, 25673), (72883, 59387), (93607, 46511))
PAIRED = "IR with day prior"


@dataclass(frozen=True)
class Mount:
    room: int
    focal: int
    side: int
    seed: int
    pose: np.ndarray
    centre: tuple[float, float]
    k1: float
    k2: float


def layout(seed: int) -> list[Box]:
    rng = np.random.default_rng(seed)
    shifts = {
        name: rng.uniform([-0.27, 0, -0.22], [0.27, 0, 0.22])
        for name in ("table", "chair", "rug", "sofa", "plant", "art")
    }
    shifts["art"][2] = 0
    shifts["art"][1] = rng.uniform(-0.21, 0.18)
    shifts["cushion"] = shifts["sofa"]
    boxes = []
    for box in BASE:
        group = "table" if box.name == "book" and box.center[2] > -1 else box.name
        xyz = np.add(box.center, shifts.get(group, 0))
        boxes.append(replace(box, center=tuple(xyz.tolist())))
    return boxes


def mounts(room: int) -> Iterator[Mount]:
    rng = np.random.default_rng(room)
    for f, k1, k2 in LENSES:
        for side in (-1, 1):
            pose = look(
                (side * rng.uniform(0.2, 3), rng.uniform(1.7, 2.6), rng.uniform(1.9, 2.65)),
                (rng.uniform(-0.6, 0.6), rng.uniform(0.75, 1.3), -1.1),
            )
            centre = (319.5 + rng.uniform(-14, 14), 179.5 + rng.uniform(-10, 10))
            yield Mount(room, f, side, int(rng.integers(2**32)), np.array(pose), centre, k1, k2)


def capture(scene, mount: Mount, night: bool) -> tuple[np.ndarray, tuple[np.ndarray, ...]]:
    rng = np.random.default_rng(mount.seed + int(night))
    focal = float(mount.focal)
    k1, k2 = mount.k1, mount.k2
    centre = mount.centre
    if night:
        # Stress the IR-cut switch. These are simulated perturbations, not a measured lens.
        focal *= 1 + rng.choice([-1, 1]) * rng.uniform(0.01, 0.03)
        k1 += rng.uniform(-0.015, 0.015)
        k2 += rng.uniform(-0.004, 0.004)
        centre = tuple(np.add(centre, rng.uniform(-1, 1, 2)).tolist())
    image = camera_view(scene, mount.pose, focal, k1, night, centre=centre, k2=k2, seed=mount.seed)
    clean = (image if night else gray(image)).astype(np.float32)
    burst = Burst()
    for n in range(30):
        noisy = np.clip(clean + rng.normal(0, 10 if night else 5, clean.shape), 0, 255)
        jpeg = cv2.imencode(".jpg", noisy.astype(np.uint8), [cv2.IMWRITE_JPEG_QUALITY, 82])[1]
        sample = cv2.imdecode(jpeg, cv2.IMREAD_GRAYSCALE)
        assert sample is not None
        burst.add(sample, n * 100)
    fused = burst.take(3000)
    assert fused is not None and fused[1] == 30
    return fused[0], burst.endpoints()


def score(mount: Mount, fit: dict) -> Error:
    if fit["registration"] != "registered":
        return Error(np.inf, np.inf, fit["reason"])
    return Error(*errors(np.array(fit["pose"]), mount.pose), None)


def measure(room: int, condition: str) -> Iterator[tuple[str, Error]]:
    scene = baseline(room, boxes=layout(room))
    if condition == "low texture":
        for face in scene.texture[: 5 * 256].reshape(5, 256, 256, 3):
            face[:] = face.mean(axis=(0, 1))
    refs = []
    for frame in scan_frames(scene, seed=room + 1):
        ref = reference(unpack({"pose": frame.pose, "evidenceRefs": ["scan"]}, frame.patch()))
        if ref is not None:
            refs.append(ref)
    for mount in mounts(room):
        image, endpoints = capture(scene, mount, condition == "IR")
        fit = locate(refs, image, temporal=endpoints)
        key = f"{room} f={mount.focal} side={mount.side}"
        print(key, condition, score(mount, fit), flush=True)
        yield condition, score(mount, fit)
        if condition == "IR":
            # Repeat the exact same IR burst, including failed daytime solves in the denominator.
            day, ends = capture(scene, mount, False)
            prior = locate(refs, day, temporal=ends)
            check = locate(refs, image, prior=prior, temporal=endpoints, day_prior=prior)
            print(key, PAIRED, score(mount, check), "day", score(mount, prior), flush=True)
            yield PAIRED, score(mount, check)


def report(rows: list[tuple[str, Error]]) -> None:
    for condition in (*CONDITIONS, PAIRED, "all cold", "all paired"):
        selected = [
            e
            for c, e in rows
            if c == condition
            or (condition == "all cold" and c != PAIRED)
            or (condition == "all paired" and c != "IR")
        ]
        strict = sum(e.within(2, 0.5) for e in selected)
        loose = sum(e.within(10, 2) for e in selected)
        lost = sum(e.reason is not None for e in selected)
        print(
            f"{condition}: {strict}/{len(selected)} strict, {loose}/{len(selected)} loose, {lost} not sure"
        )


if __name__ == "__main__":
    report(
        [
            row
            for c, rooms in zip(CONDITIONS, ROOMS, strict=True)
            for r in rooms
            for row in measure(r, c)
        ]
    )
