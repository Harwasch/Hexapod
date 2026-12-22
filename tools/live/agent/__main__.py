"""One user service polls for active and retained places. No inbound connection."""

import argparse
import asyncio
import logging
import os
from datetime import UTC, datetime
from uuid import UUID

import aiohttp

from agent.room import Room
from agent.runner import tick
from link import scene_headers


async def run() -> None:
    logging.getLogger("livekit").disabled = True
    logging.getLogger("httpx").disabled = True
    parser = argparse.ArgumentParser()
    parser.add_argument("scene", nargs="?")
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    base = os.getenv("API_BASE_URL", "").rstrip("/")
    if not args.scene and not (base and os.getenv("API_WRITE_TOKEN")):
        raise SystemExit("API_BASE_URL and API_WRITE_TOKEN required")
    previous: dict[str, tuple] = {}
    async with aiohttp.ClientSession(headers=scene_headers()) as http:
        while True:
            try:
                if args.scene:
                    urls: list[tuple[str, tuple | None]] = [(args.scene, None)]
                else:
                    async with http.get(base + "/scenes") as response:
                        response.raise_for_status()
                        scenes = await response.json()
                    urls = []
                    for entry in scenes:
                        if not entry.get("thumbnailVersion") or (
                            entry["stoppedAt"] and not entry["keepImproving"]
                        ):
                            continue
                        url = base + "/scenes/" + str(UUID(entry["id"]))
                        async with http.get(url + "/agent") as response:
                            response.raise_for_status()
                            status = await response.json()
                        now = datetime.now(UTC)
                        expiry = status["retryAt"] or (status["lease"] or {}).get("expires")
                        if expiry and datetime.fromisoformat(expiry) > now:
                            previous.pop(url, None)
                            continue
                        due = tuple(
                            t["id"]
                            for t in status["tasks"]
                            if datetime.fromisoformat(t["due"]) <= now
                        )
                        key = (entry["version"], entry["scanId"], entry["keepImproving"], due)
                        if previous.get(url) != key:
                            urls.append((url, key))
                for url, stamp in urls:
                    previous.pop(url, None)
                    async with Room(url) as room:
                        if not await tick(room) and stamp:
                            previous[url] = stamp
            except Exception as exc:  # noqa: BLE001 - reconnect on transport and native RTC failures
                print("agent poll blocked", type(exc).__name__, flush=True)
                if args.once:
                    raise SystemExit(1) from None
            if args.once:
                return
            await asyncio.sleep(5)


if __name__ == "__main__":
    asyncio.run(run())
