"""Feed raw RGB at the hub, in parallel with publishing the sensor previews."""

import asyncio
import json
import sys
from pathlib import Path

from change.worker import Writer, upsert
from link import Publisher, ms
from protocol import Packet
from register.scan import Scan
from sim.reality import HEIGHT, MOVE, WIDTH, baseline, capture, register_rig, truth
from sim.stream import Substream
from sim.tapo import baseline as source_mesh
from sim.tapo import scan_frames


async def run(scene: str, state: Path) -> None:
    writer = Writer(scene)
    await writer.connect()
    links = []
    try:
        source = source_mesh()
        estimates, checks = register_rig(source, Scan(scan_frames(source)))
        for name in ("Tapo · West", "Tapo · East", "iPhone"):
            link = Publisher(scene, "Watch", True, native_height=HEIGHT)
            await link.connect(name, "phone" if name == "iPhone" else "tapo")
            links.append(link)
        await observe(writer, state, links, estimates, checks)
    finally:
        for link in links:
            await link.room.disconnect()
        await writer.close()


async def observe(
    writer: Writer,
    state: Path,
    links: list[Publisher],
    estimates: list,
    checks: list[dict],
    auto: bool = False,
) -> None:
    for link, check in zip(links, checks, strict=True):
        await writer.request(f"/sensors/{link.sid}/calibration", check, "PUT")
        await link.update()
    sensors = [link.sid for link in links]
    await writer.publish([upsert(tile.element(["baseline"]), ms()) for tile in baseline()])
    reality = await writer.load()
    streams = [Substream(WIDTH, HEIGHT) for _ in range(2)]
    start = ms() + 1500 if auto else 0
    next_pose = 0
    with (state / "truth.json").open("w") as log:
        while True:
            if not start and (state / "play").exists():
                start = ms()
            stamp = ms()
            t = max(0.0, (stamp - start) / 1000) if start else 0.0
            frames = capture(t, stamp, sensors, streams, estimates)
            ops = reality.step(stamp, frames)
            await writer.publish(ops)
            if start and t < 12:
                print(
                    json.dumps(
                        {
                            "ms": stamp,
                            "truth": truth(t),
                            "moved": t >= MOVE,
                            "caught": ms()
                            if any(o.get("event", {}).get("kind") == "moved" for o in ops)
                            else None,
                        }
                    ),
                    file=log,
                    flush=True,
                )
            for frame, link in zip(frames, links, strict=True):
                await link.update()
                await link.frame(frame.rgb, stamp)
                if stamp >= next_pose:
                    await link.send(Packet("pose", stamp, frame.camera.pose))
                if frame.depth is not None:
                    await link.send(
                        Packet("depth", stamp, indices=tuple(frame.depth.flat), width=80, height=60)
                    )
            if stamp >= next_pose:
                next_pose = stamp + 1000
            # When processing runs late the next observation is already due.
            # Never replace a fresh observation with a same-tick prediction.
            if start and t < 11 and ms() < stamp + 100:
                await asyncio.sleep(max(0, (stamp + 100 - ms()) / 1000))
                await writer.publish(reality.step(ms(), []))
            await asyncio.sleep(max(0, (stamp + 200 - ms()) / 1000))


if __name__ == "__main__":
    asyncio.run(run(sys.argv[1], Path(sys.argv[2])))
