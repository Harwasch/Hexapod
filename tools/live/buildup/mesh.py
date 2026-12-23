"""Persist each phone's live ARKit mesh chunks so a reloaded place keeps them.

One element per chunk, `mesh:<sensor>:<anchor>`, layer mesh, class chunk, with
the exact v1 add/replace packet as preview bytes and an identity pose (mesh
vertices are already in the place frame). Updates are coalesced per chunk and
written at most every `interval` seconds; a remove packet tombstones the id.
Append-only: each write is a new revision of the same stable id.

Removes are trusted only while the phone's scan records: ARKit merges anchors
then. After Stop, after the phone leaves, or in a burst that would wipe most of
a sensor's chunks at once (a reset session), the stored chunks are kept.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
from dataclasses import dataclass, field

import aiohttp
import numpy as np
from livekit.rtc.participant import PublishDataError

from link import ms
from protocol import Packet

logger = logging.getLogger(__name__)

# Chunks per POST /versions/batch. One request per group, not per chunk: the
# Office scan's one-at-a-time writes stored its mesh 38 s (median) after receipt.
GROUP = 32

# A flush that would tombstone at least BURST chunks, and more than half of the
# sensor's known chunks, is a reset, never a run of ARKit merges.
BURST = 16


def ignored(reason: str, removes: int, chunks: int) -> None:
    print(
        json.dumps(
            {
                "event": "mesh_remove_burst_ignored",
                "reason": reason,
                "removes": removes,
                "chunks": chunks,
            }
        ),
        flush=True,
    )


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


def owner(key: str) -> str:
    """The sensor of a `mesh:<sensor>:<anchor>` id."""
    return key.split(":")[1]


@dataclass
class MeshArchive:
    writer: object  # buildup.worker.Writer
    interval: float = 2.0
    pending: dict[str, tuple[dict | None, bytes]] = field(default_factory=dict)
    versions: dict[str, int] = field(default_factory=dict)
    # Removes refused per sensor since the last flush, reported once per flush.
    refused: dict[tuple[str, str], int] = field(default_factory=dict)

    def offer(self, sensor: str, data: bytes, scanning: bool = True) -> None:
        packet = Packet.decode(data)
        if packet.kind in ("add", "update"):
            if not packet.values or not packet.indices:
                return
            item = element(sensor, packet, ms())
            self.pending[item["id"]] = (item, data)
        elif packet.kind == "remove":
            if not scanning:
                self.refuse(sensor, "stopped", 1)
                return
            self.pending[f"mesh:{sensor}:{packet.anchor}"] = (None, b"")

    def left(self, sensor: str) -> None:
        """A phone that leaves takes no unwritten removes with it."""
        keys = [k for k, (item, _) in self.pending.items() if item is None and owner(k) == sensor]
        for key in keys:
            del self.pending[key]
        if keys:
            self.refuse(sensor, "left", len(keys))

    def refuse(self, sensor: str, reason: str, count: int) -> None:
        self.refused[sensor, reason] = self.refused.get((sensor, reason), 0) + count

    def guard(self) -> None:
        """Keep the stored chunks when one flush would remove most of a sensor's mesh."""
        removes: dict[str, list[str]] = {}
        for key, (item, _) in self.pending.items():
            if item is None:
                removes.setdefault(owner(key), []).append(key)
        for sensor, keys in removes.items():
            known = {k for k in [*self.versions, *self.pending] if owner(k) == sensor}
            if len(keys) >= BURST and 2 * len(keys) > len(known):
                for key in keys:
                    del self.pending[key]
                self.refuse(sensor, "burst", len(keys))
        for (sensor, reason), count in self.refused.items():
            chunks = sum(1 for k in {*self.versions, *self.pending} if owner(k) == sensor)
            ignored(reason, count, chunks)
        self.refused = {}

    async def flush(self) -> None:
        self.guard()
        batch, self.pending = self.pending, {}
        items = list(batch.items())
        done = 0
        try:
            for start in range(0, len(items), GROUP):
                group = items[start : start + GROUP]
                await self.write_group(group)
                done += len(group)
        except (asyncio.CancelledError, Exception):
            # A disconnect or failed resync interrupts the periodic flush mid-batch. Keep what was
            # not confirmed (newer offers win) so the final drain writes it.
            for key, value in items[done:]:
                self.pending.setdefault(key, value)
            raise

    async def write_group(self, group: list[tuple[str, tuple[dict | None, bytes]]]) -> None:
        """One atomic batch request. A conflict or an old API falls back to single writes."""
        values = [
            {"op": "remove", "id": key}
            if item is None
            else {
                "op": "upsert",
                "element": item,
                "previewBase64": base64.b64encode(data).decode(),
                "expectedVersion": self.versions.get(key, 0),
            }
            for key, (item, data) in group
        ]
        try:
            results = await self.writer.batch(values)  # type: ignore[attr-defined]
        except aiohttp.ClientResponseError as exc:
            if exc.status not in (404, 405, 409, 422):
                if exc.status >= 500 or exc.status in (408, 429):
                    for key, value in group:
                        self.pending.setdefault(key, value)
                else:
                    logger.warning("Mesh batch unavailable (%s)", exc.status)
                return
            for key, (item, data) in group:
                await self.write(key, item, data)
            return
        except (aiohttp.ClientError, PublishDataError, TimeoutError):
            logger.warning("Mesh batch unavailable, retrying")
            for key, value in group:
                self.pending.setdefault(key, value)
            return
        for (key, (item, _)), result in zip(group, results, strict=True):
            if item is None:
                self.versions.pop(key, None)
            else:
                self.versions[key] = int(result["version"])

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
