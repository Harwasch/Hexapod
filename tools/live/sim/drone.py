"""Simulated camera flight in sim.room, including an optional link interruption.

Run with DRONE_SCANS=owner on a local API. No LiveKit, aircraft or remote
services. The sender and browser see the same ordered log as a phone.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import math
import os
import time
from typing import Any
from uuid import uuid4

import aiohttp
import numpy as np

from buildup.geometry import Frame
from sim.room import BASE, look, render


def picture(sensor: str, sequence: int, leg: int, ms: int) -> dict[str, Any]:
    angle = -1.45 + sequence * 0.18
    eye = (2.05 * math.sin(angle), 1.62 + 0.26 * math.cos(angle), 1.36 + 0.84 * math.cos(angle))
    target = (0.36 * eye[0], 0.89, -1.04)
    camera = look(eye, target)
    body = look(eye, (target[0], eye[1], target[2]))
    rgb, depth = render(BASE, camera, 540)
    patch = Frame(
        sensor, ms, np.array(camera), np.array([0.72, 1.28, 0.5, 0.5]), depth, rgb
    ).patch()
    return {
        "sensorId": sensor,
        "sequence": sequence,
        "leg": leg,
        "body": body,
        "camera": camera,
        "deviceMs": ms,
        "capturedMs": time.time_ns() // 1_000_000,
        "batteryPercent": max(1, 97 - sequence % 95),
        "flight": "flying",
        "tracking": "locked",
        "previewBase64": base64.b64encode(patch).decode("ascii"),
    }


async def send(port: int, count: int, pause_at: int | None) -> None:
    origin = f"http://127.0.0.1:{port}/api/v1/scenes"
    token = os.environ.get("DRONE_LOCAL_TOKEN")
    headers = {"Authorization": "Bearer " + token} if token else {}
    async with aiohttp.ClientSession(headers=headers, raise_for_status=True) as client:

        async def post(url: str, data: dict[str, Any]) -> Any:
            wire = json.dumps(data, allow_nan=False, separators=(",", ":")).encode()
            if len(wire) > 180_000:
                raise ValueError("Simulated preview too large")
            async with client.post(
                url, data=wire, headers={"Content-Type": "application/json"}, allow_redirects=False
            ) as reply:
                return await reply.json()

        scene = await post(origin, {"name": "Studio · Simulated"})
        url = origin + "/" + scene["id"] + "/drone"
        scan = await post(url, {"scanId": str(uuid4()), "name": "Neo 2", "simulated": True})
        for n in range(count):
            if n:
                # Sleep after the response: no catch-up burst after congestion.
                await asyncio.sleep(9 if n == pause_at else 1)
            data = picture(scan["sensorId"], n, 0, time.monotonic_ns() // 1_000_000)
            await post(url + "/versions", data)
            if not n:
                print("Simulated scene.html#" + scene["id"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--frames", type=int, default=24)
    parser.add_argument("--pause-at", type=int)
    args = parser.parse_args()
    asyncio.run(send(args.port, args.frames, args.pause_at))
