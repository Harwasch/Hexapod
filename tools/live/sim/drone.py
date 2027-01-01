"""Simulated camera flight in sim.room, including an optional link interruption.

Run with DRONE_SCANS=owner on a local API. No LiveKit, aircraft or remote
services. The sender and browser see the same ordered log as a phone.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import time
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import aiohttp
import numpy as np

from buildup.geometry import Frame
from sim.drone_sites import SITES, outlines
from sim.drone_sites import scene as layout
from sim.room import look, render


def picture(sensor: str, sequence: int, leg: int, ms: int, site: str = "studio") -> dict[str, Any]:
    boxes, eye, target = layout(site, sequence)
    camera = look(eye, target)
    body = look(eye, (target[0], eye[1], target[2]))
    rgb, depth = render(boxes, camera, 540)
    patch = Frame(
        sensor, ms, np.array(camera), np.array([0.72, 1.28, 0.5, 0.5]), depth, rgb
    ).patch()
    path = []
    for n in range(1, 5) if sequence else ():
        # Where it was between this picture and the one before, a second apart.
        was, toward = layout(site, sequence - 1 + n / 5)[1:]
        path.append(
            {"deviceMs": ms - 1000 + 200 * n, "body": look(was, (toward[0], was[1], toward[2]))}
        )
    ahead = [layout(site, sequence + n / 2)[1] for n in range(1, 7)]
    return {
        **({"path": path} if path else {}),
        "ahead": [[round(v, 3) for v in spot] for spot in ahead],
        "secondsLeft": max(0, 260 - sequence),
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


async def send(
    port: int,
    count: int,
    pause_at: int | None,
    site: str = "studio",
    question: bool = False,
    question_id: UUID | None = None,
) -> None:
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

        scene = await post(origin, {"name": SITES[site] + " · Simulated"})
        url = origin + "/" + scene["id"] + "/drone"
        scan = await post(url, {"scanId": str(uuid4()), "name": "Neo 2", "simulated": True})
        for n in range(count):
            if n:
                # Sleep after the response: no catch-up burst after congestion.
                await asyncio.sleep(9 if n == pause_at else 1)
            data = picture(scan["sensorId"], n, 0, time.monotonic_ns() // 1_000_000, site)
            await post(url + "/versions", data)
            if question and n in (0, 6):
                areas = outlines(site)
                value: dict[str, Any] = {
                    "leg": 0,
                    "sequence": n,
                    "scan": [areas["scan"], areas["done"]],
                    "mayFly": [areas["mayFly"]],
                    "avoid": [areas["avoid"]],
                    "done": [areas["done"]["id"]],
                    "found": [areas["found"]] if n else [],
                }
                if n:
                    value["question"] = {
                        "id": str(question_id or uuid4()),
                        "target": areas["found"]["id"],
                        "batteryPercent": 4,
                        "expiresAt": (datetime.now(UTC) + timedelta(seconds=30)).isoformat(),
                    }
                board = origin + "/" + scene["id"] + "/mission/" + scan["id"]
                async with client.put(board, json=value, allow_redirects=False) as response:
                    response.raise_for_status()
            if not n:
                print("Simulated scene.html#" + scene["id"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--frames", type=int, default=24)
    parser.add_argument("--pause-at", type=int)
    parser.add_argument("--site", choices=SITES, default="studio")
    parser.add_argument(
        "--question", action="store_true", help="Offer a simulated discovery after six seconds"
    )
    parser.add_argument("--question-id", type=UUID, help="Private ID for a simulated phone reply")
    args = parser.parse_args()
    asyncio.run(
        send(args.port, args.frames, args.pause_at, args.site, args.question, args.question_id)
    )
