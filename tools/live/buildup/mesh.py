"""Persist each phone's live ARKit mesh chunks so a reloaded place keeps them.

One element per chunk, `mesh:<sensor>:<anchor>`, layer mesh, class chunk, with
the exact v1 add/replace packet as preview bytes and an identity pose (mesh
vertices are already in the place frame). Updates are coalesced per chunk and
written at most every `interval` seconds; a remove packet tombstones the id.
Append-only: each write is a new revision of the same stable id.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field

import aiohttp
import numpy as np
from livekit.rtc.participant import PublishDataError

from link import ms
from protocol import Packet

logger = logging.getLogger(__name__)


def element(sensor: str, packet: Packet, received: int) -> dict:
    xyz = np.asarray(packet.values, dtype=float).reshape(-1, 3)
    return {
        "id": f"mesh:{sensor}:{packet.anchor}",
        "class": "chunk",
        "layer": "mesh",
        "pose": [0, 0, 0, 0, 0, 0, 1],
        "bounds": [*xyz.min(0).tolist(), *xyz.max(0).tolist()],
        "provenance": "observed",
        "evidenceRefs": [sensor],
        "deviceMs": packet.ms,
        "receivedMs": received,
    }


@dataclass
class MeshArchive:
    writer: object  # buildup.worker.Writer
    interval: float = 2.0
    pending: dict[str, tuple[dict | None, bytes]] = field(default_factory=dict)
    versions: dict[str, int] = field(default_factory=dict)

    def offer(self, sensor: str, data: bytes) -> None:
        packet = Packet.decode(data)
        if packet.kind in ("add", "update"):
            if not packet.values or not packet.indices:
                return
            item = element(sensor, packet, ms())
            self.pending[item["id"]] = (item, data)
        elif packet.kind == "remove":
            self.pending[f"mesh:{sensor}:{packet.anchor}"] = (None, b"")

    async def flush(self) -> None:
        batch, self.pending = self.pending, {}
        items = list(batch.items())
        done = 0
        try:
            for key, (item, data) in items:
                await self.write(key, item, data)
                done += 1
        except (asyncio.CancelledError, Exception):
            # A disconnect or failed resync interrupts the periodic flush mid-batch. Keep what was
            # not confirmed (newer offers win) so the final drain writes it.
            for key, value in items[done:]:
                self.pending.setdefault(key, value)
            raise

    async def write(self, key: str, item: dict | None, data: bytes) -> None:
        try:
            if item is None:
                # A restarted worker may never have seen the persisted add.
                await self.writer.remove(key)  # type: ignore[attr-defined]
                self.versions.pop(key, None)
                return
            self.versions[key] = await self.writer.commit(  # type: ignore[attr-defined]
                item, data, self.versions.get(key, 0)
            )
        except aiohttp.ClientResponseError as exc:
            if exc.status == 409:
                # Another worker or an earlier run wrote this chunk. Learn its
                # version and retry with the newest bytes on the next tick.
                self.pending.setdefault(key, (item, data))
                try:
                    await self.resync()
                except (aiohttp.ClientError, TimeoutError):
                    logger.warning("Mesh resync unavailable, retrying")
            elif exc.status >= 500 or exc.status in (408, 429):
                self.pending.setdefault(key, (item, data))
            else:
                logger.warning("Mesh chunk unavailable (%s)", exc.status)
        except (aiohttp.ClientError, PublishDataError, TimeoutError):
            logger.warning("Mesh chunk unavailable, retrying")
            self.pending.setdefault(key, (item, data))

    async def resync(self) -> None:
        rows = await self.writer.elements()  # type: ignore[attr-defined]
        self.versions = {row["id"]: row["version"] for row in rows if row["id"].startswith("mesh:")}

    async def drain(self, pause: float = 0.2) -> None:
        """Flush until nothing is pending. Retryable failures try again."""
        while self.pending:
            await self.flush()
            if self.pending:
                await asyncio.sleep(pause)

    async def run(self) -> None:
        while True:
            await asyncio.sleep(self.interval)
            await self.flush()
