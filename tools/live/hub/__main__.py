"""Continuously drain the sub stream. Hold only the latest frame of either profile."""

import asyncio
import json
import sys
from contextlib import suppress
from pathlib import Path

from hub.pump import Reader, pump
from link import Publisher
from register.check import check


async def camera(scene: str, spec: dict) -> None:
    link = Publisher(scene, "Watch", spec["simulated"])
    await link.connect(spec["name"], "tapo", spec.get("sensorId"))
    sub = Reader(spec["sub"])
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
    try:
        await pump(link, sub, spec["main"], lambda: pose)
    finally:
        if monitor:
            monitor.cancel()
            with suppress(asyncio.CancelledError):
                await monitor
        sub.stop.set()
        await link.room.disconnect()


async def run() -> None:
    await asyncio.gather(
        *(camera(sys.argv[1], s) for s in json.loads(Path(sys.argv[2]).read_text()))
    )


asyncio.run(run())
