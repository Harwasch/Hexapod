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
        for key, (item, data) in batch.items():
            try:
                if item is None:
                    if key in self.versions:
                        await self.writer.remove(key)  # type: ignore[attr-defined]
                        self.versions.pop(key, None)
                    continue
                self.versions[key] = await self.writer.commit(  # type: ignore[attr-defined]
                    item, data, self.versions.get(key, 0)
                )
            except aiohttp.ClientResponseError as exc:
                if exc.status == 409:
                    # Another worker or an earlier run wrote this chunk. Learn its
                    # version and retry with the newest bytes on the next tick.
                    await self.resync()
                    self.pending.setdefault(key, (item, data))
                else:
                    logger.warning("Mesh chunk unavailable (%s)", exc.status)
            except (aiohttp.ClientError, PublishDataError, TimeoutError):
                logger.warning("Mesh chunk unavailable, retrying")
                self.pending.setdefault(key, (item, data))

    async def resync(self) -> None:
        rows = await self.writer.elements()  # type: ignore[attr-defined]
        self.versions.update(
            {row["id"]: row["version"] for row in rows if row["id"].startswith("mesh:")}
        )

    async def run(self) -> None:
        while True:
            await asyncio.sleep(self.interval)
            await self.flush()
