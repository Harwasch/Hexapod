"""One user service polls for active and retained places. No inbound connection."""

import argparse
import asyncio
import logging
import os
from datetime import UTC, datetime
from uuid import UUID

import aiohttp

from agent import personal
from agent.compute import modal_plan
from agent.evidence import Row
from agent.room import AgentStopped, Room
from agent.runner import tick
from agent.workspace import Blocked
from link import scene_headers


def poll_key(entry: Row, status: Row, now: datetime) -> tuple:
    """Only configuration or a replenished scan can clear a judge block."""
    scan = entry["scanId"]
    balances = status["reservedCents"]
    plan = modal_plan(balances.get(scan or entry["id"], 0))
    due = tuple(t["id"] for t in status["tasks"] if datetime.fromisoformat(t["due"]) <= now)
    # Anonymous scan IDs are visible only in the snapshot. Wake on balance
    # changes too, so tick can recheck the actual scan without a new frame.
    return entry["version"], scan, entry["keepImproving"], due, plan, balances


async def run() -> None:
    logging.getLogger("livekit").disabled = True
    logging.getLogger("httpx").disabled = True
    parser = argparse.ArgumentParser()
    parser.add_argument("scene", nargs="?")
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    base = os.getenv("API_BASE_URL", "").rstrip("/")
    headers = scene_headers(modeling=True)
    if not args.scene and not (base and headers):
        raise SystemExit("API_BASE_URL and AGENT_WRITE_TOKEN required")
    previous: dict[str, tuple] = {}
    blocked: dict[str, str] = {}
    skipped: set[str] = set()  # One log line per refused scene, not one per poll.
    async with aiohttp.ClientSession(headers=headers) as http:
        while True:
            try:
                explicit = args.scene.rstrip("/") if args.scene else None
                async with http.get(explicit or base + "/scenes") as response:
                    response.raise_for_status()
                    data = await response.json()
                for entry in [data] if explicit else data:
                    url = explicit or base + "/scenes/" + str(UUID(entry["id"]))
                    if not personal.allowed(entry["id"]):
                        if entry["id"] not in skipped:
                            print(personal.refusal(entry["id"]), flush=True)
                            skipped.add(entry["id"])
                        continue
                    if not entry.get("agentEnabled", True):
                        # Re-enabling need not change the version or task queue.
                        previous.pop(url, None)
                        blocked.pop(url, None)
                        continue
                    if (not explicit and not entry.get("thumbnailVersion")) or (
                        entry["stoppedAt"] and not entry["keepImproving"]
                    ):
                        continue
                    async with http.get(url + "/agent") as response:
                        response.raise_for_status()
                        status = await response.json()
                    if not status.get("agentEnabled", True):
                        previous.pop(url, None)
                        blocked.pop(url, None)
                        continue
                    now = datetime.now(UTC)
                    expiry = status["retryAt"] or (status["lease"] or {}).get("expires")
                    if expiry and datetime.fromisoformat(expiry) > now:
                        previous.pop(url, None)
                        continue
                    try:
                        stamp = poll_key(entry, status, now)
                    except Blocked as exc:
                        previous.pop(url, None)
                        if blocked.get(url) != str(exc):
                            print("agent blocked", entry["id"], str(exc), flush=True)
                            blocked[url] = str(exc)
                        continue
                    blocked.pop(url, None)
                    if previous.get(url) == stamp:
                        continue
                    previous.pop(url, None)
                    try:
                        async with Room(url) as room:
                            if not await tick(room):
                                previous[url] = stamp
                    except AgentStopped:
                        # Disabled after polling but before claiming the lease.
                        continue
            except Exception as exc:  # noqa: BLE001 - reconnect on transport and native RTC failures
                print("agent poll blocked", type(exc).__name__, flush=True)
                if args.once:
                    raise SystemExit(1) from None
            if args.once:
                return
            await asyncio.sleep(5)


if __name__ == "__main__":
    asyncio.run(run())
