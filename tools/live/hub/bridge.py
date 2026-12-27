"""Windows child. Only a bearer on stdin and loopback aliases, never camera credentials."""

import asyncio
import logging
import sys
import time
from contextlib import suppress

import aiohttp
import cv2
from livekit import rtc

from hub.pump import Reader, pump, retry
from link import Publisher, ms

API = "https://twin-api.fly.dev/api/v1/tapo"


class Revoked(Exception):
    pass


async def authorize(http: aiohttp.ClientSession, api: str, action: str) -> list[dict]:
    async with http.post(api + "/" + action, allow_redirects=False) as response:
        if response.status == 401:
            # Only the API can signal permanent credential loss. A proxy, an old
            # deployment or an incomplete sensor roster may also reject a request.
            problem = await response.json()
            if isinstance(problem, dict) and problem.get("code") == "tapo_bridge_revoked":
                raise Revoked
        if action == "lease":
            if response.status == 204:
                return []
            raise ConnectionError
        if response.status != 200:
            raise ConnectionError
        return await response.json()


async def publish(
    http: aiohttp.ClientSession, api: str, port: int, index: int, sent: list[int], direct: bool
) -> None:
    prefix = f"rtsp://127.0.0.1:{port}/"
    sub = Reader(prefix + f"view-0{index + 1}")
    attempt = 0
    try:
        while True:
            link = Publisher("", "Watch", False)
            start = time.monotonic()
            try:
                grant = (await authorize(http, api, "publish"))[index]
                link.sid = grant["identity"].split(":")[1]
                link.room.on("data_received", link.control)
                async with asyncio.timeout(15):
                    await link.room.connect(
                        grant["url"], grant["token"], options=rtc.RoomOptions(auto_subscribe=False)
                    )
                await pump(
                    link,
                    sub,
                    prefix + f"main-0{index + 1}" if direct else None,
                    sent_at=lambda stamp: sent.__setitem__(index, stamp),
                )
            except Revoked:
                raise
            except Exception:  # noqa: BLE001 - third-party errors must stay private
                # SDK and decoder messages can contain credentials. No exception text on stdout.
                sent[index] = 0
            finally:
                sent[index] = 0
                with suppress(Exception):
                    async with asyncio.timeout(3):
                        await link.room.disconnect()
            if time.monotonic() - start > 30:
                attempt = 0
            await asyncio.sleep(retry(attempt))
            attempt += 1
    finally:
        sub.stop.set()


async def run(token: str, api: str = API, port: int = 18554, *, direct: bool = False) -> None:
    cv2.setNumThreads(1)
    sent = [0] * 3
    headers = {"Authorization": "Bearer " + token}
    async with aiohttp.ClientSession(
        headers=headers, timeout=aiohttp.ClientTimeout(total=4)
    ) as http:
        attempt = 0
        while True:
            tasks = []
            try:
                await authorize(http, api, "lease")
                tasks = [
                    asyncio.create_task(publish(http, api, port, i, sent, direct)) for i in range(3)
                ]
                while True:
                    done, _ = await asyncio.wait(
                        tasks, timeout=2, return_when=asyncio.FIRST_COMPLETED
                    )
                    for task in done:
                        task.result()
                    await authorize(http, api, "lease")
                    attempt = 0
                    print("publishing" if max(sent) > ms() - 3500 else "idle", flush=True)
            except Revoked:
                print("revoked", flush=True)
                return
            except (aiohttp.ClientError, OSError, ValueError):
                print("idle", flush=True)
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
            await asyncio.sleep(retry(attempt))
            attempt += 1


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    with suppress(Exception):
        asyncio.run(run(sys.stdin.readline().strip(), direct="--direct" in sys.argv[1:]))
