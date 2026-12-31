"""Periodic sub-stream checks against a local baseline. Persist before publishing poses."""

import asyncio
import os
from collections.abc import Callable
from pathlib import Path

import aiohttp
import cv2
import numpy as np

from register.mesh import Mesh
from register.solve import Estimate, errors, register


def drifted(anchor: np.ndarray, pose: np.ndarray) -> bool:
    """Use the same registration check at the hub and on room subscribers."""
    cm, deg = errors(anchor, pose)
    return cm >= 2 or deg >= 0.5


def calibration(estimate: Estimate | None, anchor: np.ndarray | None, spec: dict) -> dict:
    state = "lost"
    if estimate:
        state = "registered"
        if anchor is not None and drifted(anchor, estimate.pose):
            state = "drift"
    fallback = anchor if anchor is not None else np.array(spec["candidates"][0])
    return {
        "pose": (estimate.pose if estimate else fallback).tolist(),
        "quality": 1 / (1 + estimate.residual) if estimate else 0,
        "resolution": spec["resolution"],
        "intrinsics": spec["intrinsics"],
        "distortion": spec.get("distortion"),
        "method": "mesh/SIFT/PnP-RANSAC/LK-LM",
        "registration": state,
        "residualPx": estimate.residual if estimate else None,
        "inliers": estimate.inliers if estimate else 0,
    }


def solve(mesh: Mesh, frames: list[np.ndarray], spec: dict, anchor: np.ndarray | None) -> dict:
    fx, fy, cx, cy = spec["intrinsics"]
    k = np.array([[fx, 0, cx], [0, fy, cy], [0, 0, 1]], float)
    candidates = [np.array(p, float) for p in spec["candidates"]]
    if anchor is not None:
        candidates.insert(0, anchor)
    estimate = None
    if len(frames) >= 3 and all(list(f.shape[1::-1]) == spec["resolution"] for f in frames):
        distortion = np.array(spec["distortion"], float) if spec.get("distortion") else None
        try:
            estimate = register(mesh, frames, candidates, k, distortion)
        except cv2.error:
            pass
    return calibration(estimate, anchor, spec)


async def check(
    scene: str,
    sid: str,
    spec: dict,
    latest: Callable[[], tuple[int, np.ndarray] | None],
    publish: Callable[[list[float] | None], None],
    *,
    simulated: bool,
) -> None:
    url = f"{scene}/sensors/{sid}/calibration"
    token = os.environ.get("API_WRITE_TOKEN")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    anchor = None
    mesh: Mesh | None = None
    previous = 0
    async with aiohttp.ClientSession(
        headers=headers, timeout=aiohttp.ClientTimeout(total=10)
    ) as client:
        while True:
            try:
                if mesh is None:
                    async with client.get(url) as response:
                        response.raise_for_status()
                        history = await response.json()
                        # Anchor to the original fix, so slow creep cannot reset the reference.
                        anchor = next(
                            (
                                np.array(c["pose"])
                                for c in history
                                if c.get("registration") == "registered"
                            ),
                            None,
                        )
                    if simulated:
                        from sim.tapo import reconstruction

                        mesh = await asyncio.to_thread(reconstruction)
                    else:
                        mesh = await asyncio.to_thread(Mesh.load, Path(spec["baseline"]))
                frames = []
                for _ in range(100):
                    sample = latest()
                    if sample and sample[0] > previous:
                        previous, image = sample
                        frames.append(image)
                        if len(frames) == 3:
                            break
                    await asyncio.sleep(0.1)
                result = await asyncio.to_thread(solve, mesh, frames, spec, anchor)
                async with client.put(url, json=result) as response:
                    response.raise_for_status()
                    # A manual save can win while the mesh solve is in flight.
                    result = await response.json()
                if result["registration"] == "registered":
                    if anchor is None:
                        anchor = np.array(result["pose"])
                    publish(result["pose"])
                else:
                    publish(None)
                await asyncio.sleep(spec.get("intervalSeconds", 60))
            except (aiohttp.ClientError, OSError, TimeoutError):
                publish(None)
                await asyncio.sleep(5)
