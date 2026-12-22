import argparse
import asyncio
import json
import time
from contextlib import suppress
from pathlib import Path

import aiohttp
import numpy as np

from buildup.geometry import Frame
from link import Publisher, ms, scene_headers
from protocol import PRESETS, Packet
from sim.lidar import LENS, Chunks, reported, returns
from sim.room import export, path, render, scan_still, world


async def watch_stop(link: Publisher) -> None:
    async with aiohttp.ClientSession(headers=scene_headers()) as session:
        while True:
            await asyncio.sleep(1)
            try:
                async with session.get(link.scene) as response:
                    response.raise_for_status()
                    if (await response.json()).get("stoppedAt"):
                        link.dial.base = "Watch"
                        link.dial.until = 0
                        return
            except (aiohttp.ClientError, TimeoutError):
                continue


async def run() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("scene", help="API URL ending /scenes/<id>")
    parser.add_argument("--timeline", type=Path)
    parser.add_argument("--truth", type=Path)
    parser.add_argument("--sensor")
    parser.add_argument("--first-frame", type=Path)
    args = parser.parse_args()
    timeline = json.loads(args.timeline.read_text()) if args.timeline else []
    if args.truth:
        export(args.truth, timeline)
    link = Publisher(args.scene, "Scan", True)
    link.intrinsics = [0.72, 1.28, 0.5, 0.5]
    await link.connect("iPhone", "phone", args.sensor)
    await publish(link, timeline, args.first_frame)


async def publish(link: Publisher, timeline: list[dict], first_frame: Path | None = None) -> None:
    stop = asyncio.create_task(watch_stop(link))
    start = time.monotonic()
    pose = video = depth = mesh = 0.0
    chunks = Chunks()
    rng = np.random.default_rng(62)
    integrate = distance = 0.0
    last = path(0)
    stills = 0
    next_still = 0.0

    try:
        while True:
            t = time.monotonic() - start
            p = PRESETS[await link.update()]
            true_pose = path(t) if link.dial.base == "Scan" else last
            distance += float(np.linalg.norm(np.subtract(true_pose[:3], last[:3])))
            last = true_pose
            transform = reported(true_pose, distance)
            boxes = world(t, timeline)
            if t >= pose:
                await link.send(Packet("pose", ms(), transform))
                pose = max(pose + 1 / p.poses, t)
            if t >= mesh and p.mesh:
                packet = chunks.next(ms())
                if packet:
                    await link.send(packet)
                mesh = t + 0.08
            if t >= video:
                stamp = ms()
                if first_frame:
                    first_frame.write_text(str(stamp))
                    first_frame = None
                rgb, mm = render(boxes, true_pose, p.height)
                await link.frame(rgb, stamp)
                if p.depth and t >= depth:
                    mm, conf = returns(mm, rgb, rng)
                    if p.mesh and t >= integrate:
                        frame = Frame(link.sid, stamp, np.array(transform), LENS, mm, rgb)
                        await asyncio.to_thread(chunks.integrate, frame, conf)
                        integrate = t + 0.5
                    await link.send(
                        Packet("depth", stamp, indices=tuple(mm.flat), width=80, height=60)
                    )
                    if link.level == "Scan" and stills < 2 and t >= next_still:
                        stills += 1
                        next_still = t + 0.4
                        jpeg = scan_still(rgb)
                        if jpeg:
                            await link.signal(
                                "still", ms=stamp, k=link.intrinsics, pose=transform, jpeg=jpeg
                            )
                    depth = max(t, depth + 1 / p.depth)
                await link.update(rgb)
                video = max(video + 1 / p.fps, t)
            await asyncio.sleep(0.002)
    finally:
        stop.cancel()
        with suppress(asyncio.CancelledError):
            await stop
        await link.room.disconnect()


if __name__ == "__main__":
    asyncio.run(run())
