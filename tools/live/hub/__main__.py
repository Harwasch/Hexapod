"""Continuously drain the sub stream. Hold only the latest frame of either profile."""

import asyncio
import json
import sys
import threading
from contextlib import suppress
from pathlib import Path

import av
import numpy as np

from link import Publisher, ms
from protocol import PRESETS, Packet
from register.check import check


class Reader:
    def __init__(self, url: str):
        self.last: tuple[int, np.ndarray] | None = None
        self.stop = threading.Event()
        threading.Thread(target=self.run, args=(url,), daemon=True).start()

    def run(self, url: str) -> None:
        while not self.stop.is_set():
            try:
                with av.open(
                    url,
                    options={
                        "rtsp_transport": "tcp",
                        "fflags": "nobuffer",
                        "analyzeduration": "100000",
                        "probesize": "32768",
                    },
                    timeout=6,
                ) as source:
                    source.streams.video[0].codec_context.thread_count = 1
                    for frame in source.decode(video=0):
                        if self.stop.is_set():
                            return
                        self.last = (ms(), frame.to_ndarray(format="rgb24"))
            except (av.FFmpegError, OSError):
                self.stop.wait(1)


async def camera(scene: str, spec: dict) -> None:
    link = Publisher(scene, "Watch", spec["simulated"])
    await link.connect(spec["name"], "tapo", spec.get("sensorId"))
    sub = Reader(spec["sub"])
    main = None
    pose = spec.get("pose")

    def update_pose(value: list[float] | None) -> None:
        nonlocal pose
        pose = value

    monitor = None
    if registration := spec.get("registration"):
        pose = None
        monitor = asyncio.create_task(
            check(
                scene,
                link.sid,
                registration,
                lambda: sub.last,
                update_pose,
                simulated=spec["simulated"],
            )
        )
    previous = next_video = sent = next_pose = 0.0
    try:
        while True:
            now = ms()
            sample = sub.last
            image = None
            if sample and sample[0] > previous:
                previous, image = sample
            level = await link.update(image)
            preset = PRESETS[level]
            if preset.mesh and not main:
                main = Reader(spec["main"])
            if not preset.mesh and main:
                main.stop.set()
                main = None
            if main and main.last and main.last[0] > now - 500:
                sample = main.last
            if sample and sample[0] > sent and now >= next_video:
                stamp, rgb = sample
                await link.frame(rgb, stamp)
                sent = stamp
                next_video = max(now, next_video + 1000 / preset.fps)
            if pose is not None and now >= next_pose:
                await link.send(Packet("pose", ms(), tuple(pose)))
                next_pose = max(now, next_pose + 1000 / preset.poses)
            await asyncio.sleep(0.005)
    finally:
        if monitor:
            monitor.cancel()
            with suppress(asyncio.CancelledError):
                await monitor
        sub.stop.set()
        if main:
            main.stop.set()
        await link.room.disconnect()


async def run() -> None:
    await asyncio.gather(
        *(camera(sys.argv[1], s) for s in json.loads(Path(sys.argv[2]).read_text()))
    )


asyncio.run(run())
