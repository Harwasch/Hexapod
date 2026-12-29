"""T4 calls submit on trusted worker observations. One durable queue per scene."""

from __future__ import annotations

import argparse
import asyncio
import json
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from uuid import uuid4

import aiohttp
from livekit import rtc
from livekit.rtc.participant import PublishDataError

from link import join, post, scene_headers


@dataclass(frozen=True)
class Signal:
    tile_id: str
    version: int
    reason: Literal["coverage", "disagreement"]

    def __post_init__(self) -> None:
        if not isinstance(self.tile_id, str) or not 0 < len(self.tile_id) <= 160:
            raise ValueError("invalid tile")
        if type(self.version) is not int or not 0 < self.version <= 2**53 - 1:
            raise ValueError("invalid scene version")
        if self.reason not in ("coverage", "disagreement"):
            raise ValueError("invalid reason")

    @classmethod
    def decode(cls, body: dict) -> Signal:
        return cls(body["tileId"], body["version"], body["reason"])

    def encode(self) -> dict:
        return {"reason": self.reason, "tileId": self.tile_id, "version": self.version}


@dataclass(frozen=True)
class Lease:
    change: Signal
    token: str


class Scheduler:
    """Coalesce by tile. A newer observation during a rebuild remains pending."""

    def __init__(self, path: Path):
        self.db = sqlite3.connect(path)
        self.db.execute("""
        CREATE TABLE IF NOT EXISTS tiles (
          tile TEXT PRIMARY KEY, version INTEGER, reason TEXT, done INTEGER DEFAULT 0,
          token TEXT, available REAL DEFAULT 0, attempts INTEGER DEFAULT 0)
        """)
        self.enabled = False

    async def refresh(self, client: aiohttp.ClientSession, scene_url: str) -> None:
        try:
            async with client.get(scene_url) as response:
                response.raise_for_status()
                self.enabled = (await response.json()).get("keepImproving") is True
        except (aiohttp.ClientError, TimeoutError, ValueError):
            self.enabled = False

    def receive(self, packet: rtc.DataPacket) -> bool:
        if packet.topic != "refine" or not packet.participant or not self.enabled:
            return False
        if not packet.participant.identity.startswith("worker:") or len(packet.data) > 15360:
            return False
        try:
            change = Signal.decode(json.loads(packet.data))
        except (ValueError, TypeError, KeyError, RecursionError):
            return False
        self.submit(change)
        # A replay of a committed or superseded revision also gets a receipt.
        return True

    def submit(self, change: Signal) -> bool:
        if not self.enabled:
            return False
        with self.db:
            return (
                self.db.execute(
                    """INSERT INTO tiles(tile, version, reason) VALUES (?, ?, ?)
                ON CONFLICT(tile) DO UPDATE SET version=excluded.version, reason=excluded.reason
                WHERE excluded.version > tiles.version""",
                    (change.tile_id, change.version, change.reason),
                ).rowcount
                == 1
            )

    def pending(self) -> bool:
        """The separate room listener can enqueue work between local changes."""
        return (
            self.db.execute(
                "SELECT 1 FROM tiles WHERE done<version AND available<=? LIMIT 1",
                (time.time(),),
            ).fetchone()
            is not None
        )

    def claim(self, *, ttl: int = 120) -> Lease | None:
        if not self.enabled:
            return None
        now = time.time()
        token = uuid4().hex
        with self.db:
            row = self.db.execute(
                """UPDATE tiles SET token=?, available=?, attempts=attempts+1
                WHERE tile=(SELECT tile FROM tiles WHERE done<version AND available<=?
                  ORDER BY available, version LIMIT 1) RETURNING tile,version,reason""",
                (token, now + ttl, now),
            ).fetchone()
        return Lease(Signal(*row), token) if row else None

    def finish(self, lease: Lease, *, committed: bool) -> bool:
        """Acknowledge only after the tile revision commits. Back off failed work."""
        with self.db:
            return (
                self.db.execute(
                    """UPDATE tiles SET token=NULL,
                done=CASE WHEN ? THEN ? ELSE done END,
                available=CASE WHEN ? THEN 0 ELSE ? + min(300, 1 << min(attempts, 9)) END,
                attempts=CASE WHEN ? THEN 0 ELSE attempts END
                WHERE tile=? AND token=?""",
                    (
                        committed,
                        lease.change.version,
                        committed,
                        time.time(),
                        committed,
                        lease.change.tile_id,
                        lease.token,
                    ),
                ).rowcount
                == 1
            )


async def publish_change(room: rtc.Room, change: Signal) -> bool:
    """Return True only once a worker has durably received this revision."""
    data = json.dumps(change.encode(), separators=(",", ":")).encode()
    confirmed = asyncio.Event()

    def receipt(packet: rtc.DataPacket) -> None:
        if (
            packet.topic == "refine.ack"
            and packet.participant
            and packet.participant.identity.startswith("worker:")
            and packet.data == data
        ):
            confirmed.set()

    room.on("data_received", receipt)
    try:
        # A reliable packet can precede discovery of its sender on a fresh connection.
        async with asyncio.timeout(8):
            while not confirmed.is_set():
                try:
                    await room.local_participant.publish_data(data, topic="refine", reliable=True)
                except PublishDataError:
                    return False
                try:
                    await asyncio.wait_for(confirmed.wait(), 0.5)
                except TimeoutError:
                    continue
            return True
    except TimeoutError:
        return False
    finally:
        room.off("data_received", receipt)


#: Seconds between reads of the place's "Keep improving" switch.
ASK_S = 15.0


async def listen(scene_url: str, path: Path) -> None:
    """Optional separate scheduler process. T4 can also submit in process."""
    queue = Scheduler(path)
    room = rtc.Room()
    loop = asyncio.get_running_loop()
    receipts: asyncio.Queue[tuple[str, bytes]] = asyncio.Queue(maxsize=256)

    def receive(packet: rtc.DataPacket) -> None:
        if queue.receive(packet) and packet.participant and not receipts.full():
            receipts.put_nowait((packet.participant.identity, packet.data))

    try:
        grant = await post(scene_url + "/token", {"role": "worker"})
        async with aiohttp.ClientSession(
            headers=scene_headers(), timeout=aiohttp.ClientTimeout(total=5)
        ) as client:
            await queue.refresh(client, scene_url)
            asked = loop.time()
            room.on("data_received", receive)
            await join(room, grant, "refine", rtc.RoomOptions(auto_subscribe=False))
            while room.isconnected():
                try:
                    async with asyncio.timeout(2):
                        while True:
                            sender, data = await receipts.get()
                            await room.local_participant.publish_data(
                                data,
                                reliable=True,
                                topic="refine.ack",
                                destination_identities=[sender],
                            )
                except (TimeoutError, PublishDataError):
                    if loop.time() - asked >= ASK_S:
                        await queue.refresh(client, scene_url)
                        asked = loop.time()
    finally:
        await room.disconnect()
        queue.db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("scene_url")
    parser.add_argument("database", type=Path)
    args = parser.parse_args()
    asyncio.run(listen(args.scene_url, args.database))
