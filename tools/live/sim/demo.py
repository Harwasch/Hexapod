"""One simulated room. Start with scripts/dev-up.sh --demo and touch $LIVE_STATE/play."""

import argparse
import asyncio
import logging
from pathlib import Path

import numpy as np

from agent.build import build
from agent.geometry import Frame as View
from agent.refine import Observation
from agent.room import Room
from agent.spot import Library
from agent.vision import Local
from buildup.geometry import Frame, supported_depth
from buildup.worker import Builder
from buildup.worker import Writer as PhotoWriter
from change.worker import Writer
from link import Publisher, ms, post
from protocol import Packet
from register.scan import Scan
from sim.lidar import LENS, Chunks, reported, returns
from sim.observe import observe
from sim.reality import CAMERAS, HEIGHT, register_rig
from sim.room import BASE, path, render
from sim.tapo import baseline, scan_frames


async def run(scene: str, state: Path, interactive: bool) -> None:
    logging.getLogger("livekit").disabled = True
    writer = Writer(scene)
    await writer.connect()
    phone = Publisher(scene, "Scan", True, native_height=540)
    phone.intrinsics = LENS.tolist()
    await phone.connect("iPhone", "phone")
    links = [phone]
    builder = Builder(PhotoWriter(scene, writer.room), None)
    publish = asyncio.create_task(builder.publish())
    try:
        while interactive and not (state / "play").exists():
            await asyncio.sleep(0.1)
        source = await asyncio.to_thread(baseline)
        sweep = await asyncio.to_thread(scan_frames, source)
        chunks = Chunks()
        views = []
        rng = np.random.default_rng(56)
        async with Room(scene) as agent:
            for i in range(25):
                stamp = ms()
                if i < 20:
                    pose = path(i)
                    rgb, mm = render(BASE, pose, 540)
                    noisy, confidence = returns(mm, rgb, rng)
                    f = Frame(
                        phone.sid, stamp, np.array(reported(pose, i * 0.45)), LENS, noisy, rgb
                    )
                    chunks.integrate(f, confidence)
                    f.depth = supported_depth(noisy)
                    views.append(
                        View(f.id, tuple(f.pose), (691.2, 691.2, 480.0, 270.0), rgb, f.depth, True)
                    )
                else:
                    f = sweep[i - 20]
                    f.ms = stamp
                    f.sensor = phone.sid
                await phone.update()
                await phone.send(Packet("pose", stamp, tuple(f.pose)))
                await phone.frame(f.rgb, stamp)
                await phone.send(
                    Packet("depth", stamp, indices=tuple(f.depth.flat), width=80, height=60)
                )
                await builder.add(f)
                for _ in range(6):
                    packet = chunks.next(ms())
                    if packet:
                        await phone.send(packet)
                    await asyncio.sleep(0.06)
            mesh = [chunks.packet(k, ms()) for k in chunks.cells]
            # Give the demo time to display each completed stage.
            # Only the interactive demo is paced. The experiments time native work.
            shown: set[str] = set()

            async def display(route: str, data: dict) -> None:
                layer = data.get("element", {}).get("layer")
                if interactive and layer in ("agent/big", "agent/small") and layer not in shown:
                    shown.add(layer)
                    await asyncio.sleep(1.8)
                await agent.write(route, data)

            await build(
                mesh,
                views[::3],
                views[1::3],
                Library(),
                Local(),
                display,
                Observation(ms(), "demo"),
            )
        head = await writer.request("", method="GET")
        await post(scene.rsplit("/", 1)[0] + "/phone/" + head["scanId"] + "/stop", {})
        phone.native_height = HEIGHT
        phone.dial.base = "Watch"
        await phone.update()
        parked = CAMERAS[-1].pose
        image, _ = render(BASE, parked, HEIGHT)
        while not (await writer.request("", method="GET"))["quality"]:
            await phone.update()
            await phone.send(Packet("pose", ms(), reported(parked, 2.4)))
            await phone.frame(image, ms())
            if not interactive:
                await post(scene + "/build", {"quality": "high", "keepImproving": True})
                break
            await asyncio.sleep(0.25)
        estimates, checks = await asyncio.to_thread(register_rig, source, Scan(sweep))
        for i, name in enumerate(("Tapo · West", "Tapo · East")):
            link = Publisher(scene, "Watch", True, native_height=HEIGHT)
            await link.connect(name, "tapo")
            links.insert(i, link)
        await observe(writer, state, links, estimates, checks, auto=True)
    finally:
        publish.cancel()
        await asyncio.gather(publish, return_exceptions=True)
        for link in links:
            await link.room.disconnect()
        await writer.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("scene")
    parser.add_argument("state", type=Path)
    parser.add_argument("--interactive", action="store_true")
    args = parser.parse_args()
    asyncio.run(run(args.scene, args.state, args.interactive))
