import argparse
import asyncio
import json
import time
from contextlib import suppress
from pathlib import Path

import aiohttp

from link import Publisher, ms
from protocol import PRESETS, Packet
from sim.room import export, path, render, scan_still, world


async def watch_stop(link: Publisher) -> None:
    async with aiohttp.ClientSession() as session:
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
    stop = asyncio.create_task(watch_stop(link))
    start = time.monotonic()
    pose = video = depth = mesh = 0.0
    cursor = 0
    stills = 0
    next_still = 0.0
    active: set[int] = set()
    try:
        while True:
            t = time.monotonic() - start
            p = PRESETS[await link.update()]
            transform = path(t)
            boxes = world(t, timeline)
            if t >= pose:
                await link.send(Packet("pose", ms(), transform))
                pose = max(pose + 1 / p.poses, t)
            if t >= mesh and p.mesh:
                for key in active - set(range(len(boxes))):
                    await link.send(Packet("remove", ms(), anchor=key))
                    active.remove(key)
                cursor %= len(boxes)
                box = boxes[cursor]
                await link.send(box.mesh(cursor, ms(), "update" if cursor in active else "add"))
                active.add(cursor)
                cursor += 1
                mesh = t + 0.04
            if t >= video:
                stamp = ms()
                if args.first_frame:
                    args.first_frame.write_text(str(stamp))
                    args.first_frame = None
                rgb, mm = render(boxes, transform, p.height)
                await link.frame(rgb, stamp)
                if p.depth and t >= depth:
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


asyncio.run(run())
