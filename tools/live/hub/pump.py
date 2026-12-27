"""Drain RTSP independently of room flow control. Never queue decoded frames."""

import asyncio
import random
import threading
from collections.abc import Callable

import av
import numpy as np
from livekit import rtc

from link import Publisher, ms
from protocol import PRESETS, Packet


def retry(attempt: int) -> float:
    return random.uniform(0.5, 1.0) * min(30, 2 ** min(5, attempt))


class Reader:
    def __init__(self, url: str):
        self.last: tuple[int, np.ndarray] | None = None
        self.stop = threading.Event()
        threading.Thread(target=self.run, args=(url,), daemon=True).start()

    def run(self, url: str) -> None:
        attempt = 0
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
                        attempt = 0
                        self.last = (ms(), frame.to_ndarray(format="rgb24"))
            except (av.FFmpegError, OSError, IndexError, ValueError):
                pass
            self.last = None
            self.stop.wait(retry(attempt))
            attempt += 1


async def pump(
    link: Publisher,
    sub: Reader,
    main_url: str | None,
    current_pose: Callable[[], list[float] | None] = lambda: None,
    sent_at: Callable[[int], None] = lambda _: None,
) -> None:
    main = None
    previous = next_video = sent = next_pose = 0.0
    try:
        while link.room.connection_state == rtc.ConnectionState.CONN_CONNECTED:
            now = ms()
            sample = sub.last
            image = None
            if sample and sample[0] > previous:
                previous, image = sample
            level = await link.update(image)
            preset = PRESETS[level]
            if preset.mesh and main_url and not main:
                main = Reader(main_url)
            if not preset.mesh and main:
                main.stop.set()
                main = None
            if main and main.last and main.last[0] > now - 500:
                sample = main.last
            if sample and sample[0] > sent and now >= next_video:
                stamp, rgb = sample
                await link.frame(rgb, stamp)
                sent_at(stamp)
                sent = stamp
                next_video = max(now, next_video + 1000 / preset.fps)
            pose = current_pose()
            if pose is not None and now >= next_pose:
                await link.send(Packet("pose", ms(), tuple(pose)))
                next_pose = max(now, next_pose + 1000 / preset.poses)
            await asyncio.sleep(0.005)
    finally:
        if main:
            main.stop.set()
