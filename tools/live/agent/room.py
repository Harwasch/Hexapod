"""Outbound harness connection. Evidence comes only from the partitioned API snapshot."""

from typing import Any, Self

import aiohttp
from livekit import rtc

from link import join, scene_headers


class AgentStopped(Exception):
    """The operator or API revoked this job. There is no lease to release."""


class Room:
    def __init__(self, url: str):
        self.url = url.rstrip("/")
        self.rtc = rtc.Room()

    async def api(self, path: str, data: dict[str, Any] | None = None) -> Any:
        async with self.http.request(
            "GET" if data is None else "POST", self.url + path, json=data
        ) as r:
            if r.status == 409 and path.startswith("/agent/"):
                problem = await r.json()
                if problem.get("code") in ("agent_disabled", "agent_lease_lost"):
                    raise AgentStopped
            r.raise_for_status()
            return await r.json()

    async def __aenter__(self) -> Self:
        self.http = aiohttp.ClientSession(headers=scene_headers(modeling=True))
        try:
            grant = await self.api("/token", {"role": "worker"})
            await join(self.rtc, grant, "agent", rtc.RoomOptions(auto_subscribe=False))
        except BaseException:
            await self.http.close()
            raise
        return self

    async def __aexit__(self, *args: object) -> None:
        try:
            await self.rtc.disconnect()
        finally:
            await self.http.close()
