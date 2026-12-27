"""Reproducible CPU benchmark. Compare one noisy frame with 30 from the same mount."""

from dataclasses import dataclass

import cv2
import numpy as np

from buildup.places import unpack
from register.automatic import locate, reference
from register.burst import Burst
from register.solve import errors, gray
from sim.room import look
from sim.tapo import baseline, camera_view, scan_frames

# Focal pixels on a 640-wide image, k1, k2. All are unknown to registration.
LENSES = (
    (205, -0.12, 0.025),
    (270, 0.07, -0.01),
    (340, -0.18, 0.045),
    (430, 0.04, 0.015),
    (520, -0.11, -0.02),
    (700, 0.09, 0.04),
    (925, -0.16, 0.035),
)
CONDITIONS = ("day", "low texture", "IR")


@dataclass
class Error:
    cm: float
    degrees: float
    reason: str | None

    def within(self, cm: float, degrees: float) -> bool:
        return self.reason is None and self.cm <= cm and self.degrees <= degrees

    def __str__(self) -> str:
        return self.reason or f"{self.cm:.2f}cm {self.degrees:.2f}deg"


@dataclass
class Trial:
    condition: str
    focal: int
    side: int
    single: Error
    fused: Error
    count: int


def measure() -> list[Trial]:
    trials = []
    for group, condition in enumerate(CONDITIONS):
        scene = baseline(1501 + group)
        if condition == "low texture":
            # Bare walls, floor and rugs on both the phone and the camera.
            for i in range(5):
                face = scene.texture[256 * i : 256 * (i + 1)]
                face[:] = face.mean(axis=(0, 1))
        refs = []
        for frame in scan_frames(scene):
            ref = reference(unpack({"pose": frame.pose, "evidenceRefs": ["scan"]}, frame.patch()))
            if ref is not None:
                refs.append(ref)
        night = condition == "IR"
        for index, (f, k1, k2) in enumerate(LENSES):
            for side in (-1, 1):
                rng = np.random.default_rng(3200 + 100 * group + 2 * index + side)
                truth = np.array(
                    look(
                        (side * rng.uniform(0.2, 3), rng.uniform(1.7, 2.6), rng.uniform(1.9, 2.65)),
                        (rng.uniform(-0.6, 0.6), rng.uniform(0.75, 1.3), -1.1),
                    )
                )
                centre = (319.5 + rng.uniform(-14, 14), 179.5 + rng.uniform(-10, 10))
                image = camera_view(scene, truth, f, k1, night, centre=centre, k2=k2)
                clean = (image if night else gray(image)).astype(np.float32)
                burst = Burst()
                for n in range(30):
                    noise = rng.normal(0, 10 if night else 5, clean.shape)
                    noisy = np.clip(clean + noise, 0, 255).astype(np.uint8)
                    encoded = cv2.imencode(".jpg", noisy, [cv2.IMWRITE_JPEG_QUALITY, 82])[1]
                    sample = cv2.imdecode(encoded, cv2.IMREAD_GRAYSCALE)
                    assert sample is not None
                    if n == 0:
                        single = evaluate(refs, sample, truth)
                    burst.add(sample, n * 100)
                fused = burst.take(3000)
                assert fused is not None
                result = evaluate(refs, fused[0], truth, burst.endpoints())
                trials.append(Trial(condition, f, side, single, result, fused[1]))
                print(
                    f"{condition} f={f} side={side} single={single} n={fused[1]} fused={result}",
                    flush=True,
                )
    return trials


def evaluate(
    refs: list, image: np.ndarray, truth: np.ndarray, temporal: tuple[np.ndarray, ...] = ()
) -> Error:
    fit = locate(refs, image, temporal=temporal)
    if fit["registration"] != "registered":
        return Error(np.inf, np.inf, fit["reason"])
    return Error(*errors(np.array(fit["pose"]), truth), None)


def summary(trials: list[Trial]) -> None:
    for condition in (*CONDITIONS, "all"):
        selected = [t for t in trials if condition == "all" or t.condition == condition]
        for mode in ("single", "fused"):
            results = [getattr(t, mode) for t in selected]
            strict = sum(r.within(2, 0.5) for r in results)
            loose = sum(r.within(10, 2) for r in results)
            lost = sum(r.reason is not None for r in results)
            print(
                f"{condition} {mode}: {strict}/{len(results)} at 2cm/0.5deg, {loose}/{len(results)} at 10cm/2deg, {lost} not sure"
            )


if __name__ == "__main__":
    summary(measure())
