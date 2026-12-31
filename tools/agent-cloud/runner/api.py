"""The service claims and controls the run. Only its place key can read the place."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID, uuid4

import httpx2

from .retry import Backoff

API_WINDOW = 15 * 60

type Json = dict[str, Any]


class Stop(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def stopped(code: str | None) -> Stop:
    if code in {"cap_reached", "budget_exhausted"}:
        return Stop("cap_reached")
    if code in {
        "daily_cap",
        "agent_disabled",
        "cancelled",
        "max_age",
        "no_gain",
        "provider_error",
        "refusal",
    }:
        return Stop(code)
    return Stop("machine_lost")


@dataclass(frozen=True)
class Reservation:
    id: UUID
    reserved: int
    left: int


@dataclass
class RunAPI:
    http: httpx2.AsyncClient
    scene: UUID
    run: UUID
    service_key: str = field(repr=False)
    place_key: str = field(default="", init=False, repr=False)
    check_providers: bool = field(default=False, init=False)
    detached: bool = field(default=False, init=False)
    # A machine renewal must not consume the balance between sizing and reservation.
    billing: asyncio.Lock = field(default_factory=asyncio.Lock, init=False, repr=False)

    @property
    def path(self) -> str:
        return f"/api/v1/scenes/{self.scene}/agent/runs/{self.run}"

    async def _request(self, method: str, path: str, key: str, body: Json | None = None) -> Json:
        backoff = Backoff(API_WINDOW)
        try:
            async with asyncio.timeout(API_WINDOW):
                while True:
                    try:
                        response = await self.http.request(
                            method,
                            path,
                            headers={
                                "Authorization": f"Bearer {key}",
                                **({"X-Provider-Checks": "1"} if path.endswith("/claim") else {}),
                            },
                            json=body,
                        )
                        if response.status_code not in {502, 503, 504}:
                            break
                    except httpx2.TransportError:
                        pass
                    if not await backoff.wait():
                        raise Stop("machine_lost")
            if response.status_code in {401, 403, 404} and key == self.place_key:
                # A replacement may already own this run. Never end it with the service key.
                self.detached = True
                raise Stop("cancelled")
            data = response.json() if response.content else {}
            if not isinstance(data, dict):
                raise Stop("machine_lost")
            if not response.is_success:
                raise stopped(data.get("reason") or data.get("code"))
            if path.endswith("/claim"):
                self.check_providers = response.headers.get("X-Provider-Checks") == "1"
            if path.endswith("/beat"):
                data["openai"] = response.headers.get("X-OpenAI-Allowed") == "1"
            return data
        except (TimeoutError, httpx2.HTTPError, ValueError, AttributeError) as exc:
            raise Stop("machine_lost") from exc

    async def claim(self) -> None:
        reply = await self._request("POST", self.path + "/claim", self.service_key)
        key = reply.get("placeKey")
        if not isinstance(key, str) or not key or key == self.service_key:
            raise Stop("machine_lost")
        self.place_key = key

    async def remaining(self) -> int:
        run = await self._request("GET", "/api/v1/agent/run", self.place_key)
        if run.get("id") != str(self.run) or run.get("route") != "ours":
            self.detached = True
            raise Stop("machine_lost")
        if run["status"] not in {"starting", "running"}:
            raise stopped(run.get("reason") or "cancelled")
        return int(run["capMicrousd"]) - int(run["spentMicrousd"])

    async def beat(self) -> bool:
        reply = await self._request(
            "POST", "/api/v1/agent/run/beat", self.place_key, {"state": "running"}
        )
        if reply.get("stop") is not False:
            raise stopped(reply.get("reason") or "cancelled")

        return reply["openai"] is True

    async def state(
        self, status: str, sandbox: str | None = None, reason: str | None = None
    ) -> None:
        body: Json = {"status": status}
        if sandbox:
            body["sandboxId"] = sandbox
        if reason:
            body["reason"] = reason
        await self._request("POST", self.path + "/state", self.service_key, body)

    async def reserve(self, provider: str, model: str | None, units: dict[str, int]) -> Reservation:
        charge = uuid4()
        data = await self._request(
            "POST",
            self.path + "/charges",
            self.service_key,
            {
                "id": str(charge),
                "kind": "model" if model else "machine",
                "provider": provider,
                "model": model,
                "units": units,
            },
        )
        if data.get("id") != str(charge):
            raise Stop("machine_lost")
        return Reservation(charge, data["reservedMicrousd"], data["leftMicrousd"])

    async def settle(self, charge: Reservation, units: dict[str, int] | None) -> None:
        await self._request(
            "PATCH",
            self.path + f"/charges/{charge.id}",
            self.service_key,
            {"units": units} if units is not None else {"unknown": True},
        )

    async def read(self, tool: str) -> Json:
        data = await self._request(
            "POST",
            "/api/v1/mcp",
            self.place_key,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": tool, "arguments": {}},
            },
        )
        result = data["result"]
        if result.get("isError"):
            if "agent_disabled" in str(result):
                raise Stop("agent_disabled")
            raise Stop("machine_lost")
        return dict(result["structuredContent"])


@dataclass
class Progress:
    """Check the judge independently of commands, their exit codes and stdout."""

    judge: str | None
    version: int
    reserved: int
    misses: int = 0

    @classmethod
    async def start(cls, api: RunAPI) -> Progress:
        summary = await api.read("place_summary")
        if not summary["agentEnabled"]:
            raise Stop("agent_disabled")
        feedback = await api.read("get_feedback")
        return cls(
            feedback["run"],
            (summary["currentVersion"] or {}).get("version", 0),
            summary["budget"]["reservedCents"],
        )

    async def check(self, api: RunAPI) -> None:
        judge = (await api.read("get_feedback"))["run"]
        if judge == self.judge:
            return
        summary = await api.read("place_summary")
        if not summary["agentEnabled"]:
            raise Stop("agent_disabled")
        version = (summary["currentVersion"] or {}).get("version", 0)
        # A command may submit several proposals. Feedback identifies only the last one.
        budget = summary["budget"]
        reserved = budget["reservedCents"]
        price = budget["proposalCents"]
        attempts = max(1, (reserved - self.reserved) // price) if price else 1
        self.reserved = reserved
        self.misses = 0 if version > self.version else self.misses + attempts
        self.judge, self.version = judge, version
        if self.misses >= 3:
            raise Stop("no_gain")
