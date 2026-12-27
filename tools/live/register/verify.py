"""Independent, read-only marker verification using phone keyframes and a live viewer."""

import argparse
import asyncio
import os
import struct
from collections import defaultdict
from uuid import UUID

import aiohttp
import cv2
import numpy as np
from livekit import rtc

from buildup.geometry import Frame
from buildup.places import unpack
from link import scene_headers
from register.markers import compare, detect
from register.mesh import axes
from register.solve import gray
from register.streams import FrameColors, follow_video
from register.worker import FIXED_KINDS


def corners(frame: Frame, quad: np.ndarray) -> np.ndarray | None:
    """Fit a local plane inside the print and intersect the four RGB rays.

    Axial depth is coarse. The very edge of the print may have a missing
    return. Inverse depth on a plane is affine in normalized pixel coordinates.
    """
    h, w = frame.depth.shape
    size = np.array(frame.rgb.shape[1::-1])
    uv = (quad + 0.5) / size
    mask = np.zeros((h, w), np.uint8)
    cv2.fillConvexPoly(mask, np.rint(uv * [w, h] - 0.5).astype(np.int32), 1)
    y, x = np.nonzero((cv2.erode(mask, np.ones((3, 3), np.uint8)) > 0) & (frame.depth > 0))
    if len(x) < 9:
        return None

    def rays(points: np.ndarray) -> np.ndarray:
        return np.column_stack(((points - frame.k[2:]) / frame.k[:2], np.ones(len(points))))

    samples = rays(np.column_stack(((x + 0.5) / w, (y + 0.5) / h)))
    z = frame.depth[y, x].astype(float) * 0.001
    coeff, _, rank, _ = np.linalg.lstsq(samples, 1 / z, rcond=None)
    if rank < 3 or np.sqrt(np.mean((z - 1 / (samples @ coeff)) ** 2)) > 0.02:
        return None
    directions = rays(uv)
    inverse = directions @ coeff
    if np.any(inverse <= 0):
        return None
    xyz = directions / inverse[:, None]
    # Reject a plane across a depth edge or a grazing, poorly sampled print.
    sides = np.linalg.norm(xyz - np.roll(xyz, 1, axis=0), axis=1)
    if sides.min() < 0.8 * sides.max():
        return None
    return xyz @ axes(frame.pose).T + frame.pose[:3]


def observe(sightings: dict[str, list[np.ndarray]], frame: Frame) -> None:
    for i, quad in detect(gray(frame.rgb)).items():
        xyz = corners(frame, quad)
        if xyz is not None:
            sightings[i].append(xyz)


def combine(sightings: dict[str, list[np.ndarray]]) -> dict[str, np.ndarray]:
    result = {}
    for i, views in sightings.items():
        if len(views) < 2:
            continue
        median = np.median(views, axis=0)
        error = np.linalg.norm(views - median, axis=2).max(1)
        if np.median(error) <= 0.02:
            result[i] = median
    return result


def report(targets: dict, sensors: list[dict], frames: dict[str, np.ndarray]) -> dict:
    rows = []
    for sensor in sensors:
        sid = sensor["id"]
        cal = sensor.get("calibration") or {}
        row = {
            "simulated": sensor.get("simulated", False),
            "id": sid,
            "name": sensor["name"],
            "method": cal.get("method"),
            "pass": False,
        }
        try:
            if sid not in frames:
                raise ValueError("No new video")
            cm, deg, rms = compare(frames[sid], targets, cal)
            if not np.isfinite([cm, deg, rms]).all():
                raise ValueError("Invalid reference")
            row.update(cm=cm, degrees=deg, rmsPx=rms)
            if rms > 1.5:
                raise ValueError("Inconsistent marker geometry")
            row["pass"] = cm <= 2 and deg <= 0.5
        except (ValueError, cv2.error) as error:
            row["reason"] = str(error) if isinstance(error, ValueError) else "No marker solution"
        rows.append(row)
    passed = sum(row["pass"] for row in rows)
    automatic = sum(row["pass"] and row["method"] != "manual" for row in rows)
    return {
        "cameras": rows,
        "passed": passed,
        "automatic": automatic,
        "total": len(rows),
        "nineInTen": len(rows) >= 10
        and automatic * 10 >= 9 * len(rows)
        and not any(row["simulated"] for row in rows),
    }


async def capture(grant: dict, ids: set[str]) -> dict[str, np.ndarray]:
    room = rtc.Room()
    colors = FrameColors()
    room.on("data_received", colors.data)
    room.on("participant_disconnected", colors.leave)
    frames: dict[str, np.ndarray] = {}
    tasks: set[asyncio.Task] = set()
    ready = asyncio.Event()

    async def read(sid: str, track: rtc.Track) -> None:
        if sid not in ids:
            return
        stream = rtc.VideoStream(track, capacity=1, format=rtc.VideoBufferType.I420)
        try:
            count = 0
            async for event in stream:
                image = gray(colors.rgb(sid, event.frame))
                if np.ptp(image) < 8:
                    continue
                count += 1
                if count >= 3:
                    frames[sid] = image
                    if frames.keys() >= ids:
                        ready.set()
                    return
        finally:
            await stream.aclose()

    follow_video(room, tasks, read)
    try:
        await room.connect(grant["url"], grant["token"])
        if ids:
            try:
                await asyncio.wait_for(ready.wait(), 15)
            except TimeoutError:
                pass
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await room.disconnect()
    return frames


async def verify(scene: str, phone: str | None = None) -> dict:
    async with aiohttp.ClientSession(headers=scene_headers()) as http:

        async def get(path: str) -> list[dict]:
            async with http.get(scene + path, allow_redirects=False) as response:
                response.raise_for_status()
                return await response.json()

        roster = await get("/sensors")
        phones = {
            s["id"] for s in roster if s["kind"] == "phone" and (not phone or s["id"] == phone)
        }

        def load(row: dict, data: bytes) -> Frame | None:
            try:
                return unpack(row, data)
            except (ValueError, struct.error, OSError):
                return None

        sightings: dict[str, list[np.ndarray]] = defaultdict(list)
        for row in await get("/elements"):
            if (
                row["class"] != "keyframe"
                or row["layer"] != "photo"
                or not row["evidenceRefs"]
                or row["evidenceRefs"][0] not in phones
            ):
                continue
            async with http.get(
                scene + "/previews/" + str(row["version"]), allow_redirects=False
            ) as response:
                response.raise_for_status()
                frame = load(row, await response.read())
            if frame:
                observe(sightings, frame)
        targets = combine(sightings)
        cameras = [
            s for s in await get("/sensors") if s["kind"].lower() in FIXED_KINDS | {"browser"}
        ]
        async with http.post(
            scene + "/token", json={"role": "viewer"}, allow_redirects=False
        ) as response:
            response.raise_for_status()
            grant = await response.json()
        frames = await capture(grant, {s["id"] for s in cameras})
        result = report(targets, cameras, frames)
        result["markers"] = sorted(targets)
        return result


def main() -> None:
    import json

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("place", type=UUID)
    parser.add_argument("--phone", type=UUID, help="Restrict the reference to one scan sensor")
    args = parser.parse_args()
    if not os.getenv("API_WRITE_TOKEN"):
        parser.error("Set API_WRITE_TOKEN in the environment")
    cv2.setNumThreads(1)
    scene = f"https://twin-api.fly.dev/api/v1/scenes/{args.place}"
    result = asyncio.run(verify(scene, str(args.phone) if args.phone else None))
    print(json.dumps(result, indent=2, allow_nan=False))
    if not result["nineInTen"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
