"""E1–E3, CPU only. Only the scorer and scene generator see truth."""

import argparse
import asyncio
import json
from dataclasses import replace
from time import perf_counter
from typing import Any

import cv2
import numpy as np

from agent.build import build
from agent.check import Verdict, check, render
from agent.geometry import Frame, Part, fit
from agent.refine import Observation
from agent.spot import Library
from agent.vision import Vision, backend, locate
from buildup.geometry import Frame as RGBD
from sim.lidar import LENS, Chunks, reported, returns
from sim.room import BASE, FIXED, Box, look, path
from sim.room import render as camera
from sim.tapo import burst

RIG = [*FIXED, look((0.0, 1.9, 2.55))]
NAMES = ["album", "case", "tin", "clock", "toy", "vase", "cup", "radio", "basket", "stool"]


def objects() -> list[Box]:
    result = []
    for i, name in enumerate(NAMES):
        x = (i % 5 - 2) * 0.83
        y = 0.5 + (i // 5) * 0.92
        z = -1.4 if i >= 5 else -0.65
        swatch = cv2.cvtColor(np.array([[[i * 18, 210, 225]]], np.uint8), cv2.COLOR_HSV2RGB)[0, 0]
        color = int(swatch.astype(int) @ [65536, 256, 1])
        result.append(
            Box(
                name,
                (x, y, z),
                (0.28 + 0.05 * (i % 3), 0.24 + 0.04 * (i % 4), 0.18 + 0.04 * (i % 5)),
                color,
                0.13 * i,
            )
        )
    return result


def images(boxes: list[Box], poses: list[tuple[float, ...]], prefix: str, seed: int) -> list[Frame]:
    frames = []
    rng = np.random.default_rng(seed)
    for i, pose in enumerate(poses):
        rgb, mm = camera(boxes, pose, 360)
        # Modest exposure jitter, noise and JPEG loss between captures.
        sensor = np.clip(
            rgb * rng.uniform(0.92, 1.08) + rng.normal(0, 2, rgb.shape), 0, 255
        ).astype(np.uint8)
        bits = cv2.imencode(".jpg", sensor[:, :, ::-1], [cv2.IMWRITE_JPEG_QUALITY, 88])[1]
        image = cv2.imdecode(bits, cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError("JPEG decode failed")
        decoded = image[:, :, ::-1].copy()
        noisy: np.ndarray | None
        noisy, _ = returns(mm, rgb, rng)
        if pose in FIXED:
            decoded = burst(rgb, rng, distort=False)[-1]
            noisy = None
        frames.append(
            Frame(
                f"{prefix}:{i}",
                reported(pose, 1.5 + i),
                (460.8, 460.8, 320.0, 180.0),
                decoded,
                noisy,
                True,
            )
        )
    return frames


def percentiles(samples: list[float]) -> list[float]:
    return np.percentile(samples, [50, 95]).round(5).tolist() if samples else []


async def e1(model: Vision) -> dict[str, Any]:
    truth = objects()
    views = images(BASE[:5] + truth, RIG, "e1", 1)
    catalogue = [{"className": b.name, "color": b.color} for b in truth]
    start = perf_counter()
    detections = await model.spot(views, catalogue)
    positions = locate(views, detections)
    errors = {
        b.name: round(float(np.linalg.norm(positions[b.name] - b.center) * 100), 3)
        for b in truth
        if b.name in positions
    }
    return {
        "model": type(model).__name__,
        "found": len(errors),
        "targets": len(truth),
        "centres_m": {k: p.round(4).tolist() for k, p in positions.items()},
        "error_cm": errors,
        "p50_p95_cm": percentiles(list(errors.values())),
        "elapsed_ms": round((perf_counter() - start) * 1000, 2),
    }


def moved(expected: dict[str, Part], views: list[Frame]) -> tuple[str | None, float]:
    """Vote on the old footprints only, with no access to the post-move geometry."""
    scores = {}
    gains = []
    for f in views:
        image, mask = render(list(expected.values()), f)
        bright = (image > 80) & (cv2.erode(mask, np.ones((3, 3), np.uint8))[:, :, None] > 0)
        gains.append(
            np.clip(np.median(f.image[bright] / image[bright]), 0.6, 1.5) if bright.any() else 1.0
        )
    for key, part in expected.items():
        residuals = []
        for f, gain in zip(views, gains, strict=True):
            image, mask = render([part], f)
            inside = cv2.erode(mask, np.ones((3, 3), np.uint8)).astype(bool)
            if inside.sum() >= 24:
                # Fit exposure on reliable channels before testing the colour mismatch.
                expected_rgb = image[inside].astype(float)
                measured = f.image[inside].astype(float)
                residuals.append(float(np.abs(measured - expected_rgb * gain).mean() / 255))
        if len(residuals) >= 2:
            scores[key] = float(np.median(residuals))
    if not scores:
        return None, 0.0
    winner = max(scores, key=lambda k: scores[k])
    return (winner if scores[winner] > 0.15 else None), scores[winner]


def e2() -> dict[str, Any]:
    items = objects()
    expected = {b.name: fit(b.vertices(), b.color) for b in items}
    hits = false = wrong = 0
    durations = []
    residuals: dict[str, list[float]] = {"static": [], "move": []}
    for i, b in enumerate(items):
        for moving in (False, True):
            boxes = items.copy()
            if moving:
                boxes[i] = replace(b, center=tuple(np.add(b.center, [0.46, 0, 0.28]).tolist()))
            views = images(BASE[:5] + boxes, RIG, "e2", 2 * i + int(moving))
            start = perf_counter()
            guess, score = moved(expected, views)
            durations.append(1000 * (perf_counter() - start))
            residuals["move" if moving else "static"].append(score)
            if moving:
                hits += guess == b.name
                wrong += guess is not None and guess != b.name
            else:
                false += guess is not None
    return {
        "trials_per_condition": len(items),
        "hits": hits,
        "false_alarms": false,
        "wrong": wrong,
        "p50_p95_ms": percentiles(durations),
        "p50_p95_residual": {key: percentiles(v) for key, v in residuals.items()},
    }


def summary(results: list[Verdict]) -> dict[str, Any]:
    return {
        "count": len(results),
        "accepted": sum(r.accepted for r in results),
        "rollback": sum(r.after < r.before for r in results),
        "no_view": sum(not r.evidence for r in results),
        "regressions": sum(r.kept < r.before for r in results),
        "p50_p95_before": percentiles([r.before for r in results]),
        "p50_p95_proposed": percentiles([r.after for r in results]),
        "p50_p95_kept": percentiles([r.kept for r in results]),
    }


async def e3() -> dict[str, Any]:
    chunks = Chunks()
    rng = np.random.default_rng(65)
    for i in range(22):
        pose = path(i)
        rgb, depth = camera(BASE, pose, 360)
        mm, conf = returns(depth, rgb, rng)
        chunks.integrate(RGBD("phone", i, np.array(reported(pose, i * 0.45)), LENS, mm, rgb), conf)
    mesh = [chunks.packet(k, 22000) for k in chunks.cells]
    train = images(BASE, RIG, "fit", 5)
    held = images(BASE, [path(t) for t in (1.0, 4.0, 15.0)], "held", 6)
    library = Library()
    times: dict[str, list[float]] = {"proxy": [], "commit": []}
    start = perf_counter()

    async def record(route: str, data: dict) -> None:
        elapsed = (perf_counter() - start) * 1000
        if route.endswith("instances"):
            times["commit"].append(elapsed)
        elif data.get("element", {}).get("provenance") == "predicted":
            times["proxy"].append(elapsed)

    results = await build(
        mesh, train, held, library, backend(local=True), record, Observation(0, "visit")
    )
    # Negative control: rescore accepted objects with a broken texture proposal.
    # Keep it separate from normal outcomes, including when the proposal wins.
    controls = []
    for item in library.instances.values():
        original = [Part.load(p) for p in item["parts"]]
        controls.append(check(original, [replace(p, color=0xFF00FF) for p in original], held))
    return {
        "refine": summary(results),
        "bad_texture": summary(controls),
        "p50_p95_ms": {k: percentiles(v) for k, v in times.items()},
    }


async def run() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--local", action="store_true", help="force offline swatch matching for E1")
    args = parser.parse_args()
    print(json.dumps({"E1": await e1(backend(args.local)), "E2": e2(), "E3": await e3()}, indent=2))


if __name__ == "__main__":
    asyncio.run(run())
