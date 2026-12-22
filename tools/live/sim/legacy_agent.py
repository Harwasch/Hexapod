"""Synthetic fixture for the historical object-library browser test only."""

import argparse
import asyncio
import json
import logging
from uuid import uuid4

from agent.build import build
from agent.motion import Motion
from agent.refine import Observation
from agent.room import Room
from agent.spot import Library
from agent.vision import Local
from link import ms


async def run() -> None:
    # Native RTC warnings can contain ephemeral ICE credentials.
    logging.getLogger("livekit").disabled = True
    parser = argparse.ArgumentParser()
    parser.add_argument("scene")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--outdoors", action="store_true")
    parser.add_argument("--window", type=float, default=8)
    args = parser.parse_args()
    visit = str(uuid4())
    async with Room(args.scene) as room:
        while room.rtc.isconnected():
            await asyncio.sleep(args.window)
            snapshot = await room.api("/snapshot")
            if not all(s["simulated"] for s in snapshot["sensors"]):
                raise RuntimeError("Synthetic sensors required")
            room.refresh(snapshot["sensors"])
            visit = snapshot["scene"].get("scanId") or visit
            streams = [list(series) for series in room.frames.values() if len(series) >= 3]
            if not streams or not room.mesh:
                if args.once:
                    raise RuntimeError("Need calibrated video and mesh")
                continue
            train = [s[0] for s in streams] + [s[len(s) // 2] for s in streams]
            held = [s[-1] for s in streams] + [s[-2] for s in streams if len(s) >= 5]
            room.frames.clear()
            library = Library.load(await room.api("/library"))
            shell = [e for e in snapshot["elements"] if e["layer"] == "agent/shell"]
            events = snapshot["events"]
            mesh = room.mesh.copy()
            pending = room.motion
            room.motion = Motion()
            results = await build(
                list(mesh.values()),
                train,
                held,
                library,
                Local(),
                room.write,
                Observation(ms(), visit),
                outdoors=args.outdoors,
                previous_shell=shell,
                pending=pending,
                tracking=room.motion,
                anchors={id(packet): key for key, packet in mesh.items()},
                events=events,
            )
            print(
                json.dumps(
                    {
                        "event": "agent_checked",
                        "checked": len(results),
                        "committed": sum(r.accepted for r in results),
                    }
                ),
                flush=True,
            )
            if args.once:
                break


if __name__ == "__main__":
    asyncio.run(run())
