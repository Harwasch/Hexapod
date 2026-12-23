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
class Change:
    item: dict | None
    data: bytes
    verify: bool = False
    # A refused remove must leave even the most recent unflushed bytes intact.
    previous: Change | None = None
    uncertain: bool = False


@dataclass
class MeshArchive:
    writer: object  # buildup.worker.Writer
    interval: float = 2.0
    pending: dict[str, Change] = field(default_factory=dict)
    versions: dict[str, int] = field(default_factory=dict)
    # Removes refused per sensor since the last flush, reported once per flush.
    refused: dict[tuple[str, str], int] = field(default_factory=dict)

    def offer(self, sensor: str, data: bytes, scanning: bool | None = True) -> None:
        packet = Packet.decode(data)
        if packet.kind in ("add", "update"):
            if not packet.values or not packet.indices:
                return
            item = element(sensor, packet, ms())
            self.pending[item["id"]] = Change(item, data)
        elif packet.kind == "remove":
            if scanning is False:
                self.refuse(sensor, "stopped", 1)
                return
            key = f"mesh:{sensor}:{packet.anchor}"
            prior = self.pending.get(key)
            if prior and prior.item is None:
                prior = prior.previous
            self.pending[key] = Change(None, b"", scanning is None, prior)

    def discard_remove(self, key: str) -> None:
        previous = self.pending.pop(key).previous
        if previous:
            self.pending[key] = previous

    def left(self, sensor: str) -> None:
        """A phone that leaves takes no unwritten removes with it."""
        keys = [
            k for k, change in self.pending.items() if change.item is None and owner(k) == sensor
        ]
        for key in keys:
            self.discard_remove(key)
        if keys:
            self.refuse(sensor, "left", len(keys))

    def refuse(self, sensor: str, reason: str, count: int) -> None:
        self.refused[sensor, reason] = self.refused.get((sensor, reason), 0) + count

    async def verify_pins(self) -> None:
        uncertain = {k: v for k, v in self.pending.items() if v.verify}
        if not uncertain:
            return
        try:
            recording = await self.writer.recording_sensors()  # type: ignore[attr-defined]
        except (aiohttp.ClientError, TimeoutError):
            logger.warning("Scan roster unavailable, deferring pinned removes")
            return
        for key, change in uncertain.items():
            if self.pending.get(key) is not change:
                continue
            if owner(key) in recording:
                change.verify = False
            else:
                self.discard_remove(key)
                self.refuse(owner(key), "stopped", 1)

    def guard(self) -> None:
        """Keep the stored chunks when one flush would remove most of a sensor's mesh."""
        removes: dict[str, list[str]] = {}
        for key, change in self.pending.items():
            if change.item is None:
                removes.setdefault(owner(key), []).append(key)
        for sensor, keys in removes.items():
            known = {k for k in [*self.versions, *self.pending] if owner(k) == sensor}
            if len(keys) >= BURST and 2 * len(keys) > len(known):
                for key in keys:
                    self.discard_remove(key)
                self.refuse(sensor, "burst", len(keys))
        for (sensor, reason), count in self.refused.items():
            chunks = sum(1 for k in {*self.versions, *self.pending} if owner(k) == sensor)
            ignored(reason, count, chunks)
        self.refused = {}

    async def flush(self) -> None:
        # A timeout (including cancellation while announcing) can happen
        # after the server committed. Reconcile before sending anything again.
        if any(value.uncertain for value in self.pending.values()):
            try:
                await self.resync()
            except (aiohttp.ClientError, TimeoutError):
                logger.warning("Mesh resync unavailable, retrying")
                return
        await self.verify_pins()
        self.guard()
        # Keep changes visible to left() and newer offers until acknowledged.
        items = [(k, v) for k, v in self.pending.items() if not v.verify]
        for start in range(0, len(items), GROUP):
            group = [(k, v) for k, v in items[start : start + GROUP] if self.pending.get(k) is v]
            if group:
                await self.write_group(group)

    def acknowledge(self, key: str, change: Change) -> None:
        if self.pending.get(key) is change:
            del self.pending[key]
        elif (newer := self.pending.get(key)) and newer.previous is change:
            newer.previous = None

    async def write_group(self, group: list[tuple[str, Change]]) -> None:
        """One atomic batch request. A conflict or an old API falls back to single writes."""
        values = [
            {"op": "remove", "id": key, "expectedVersion": self.versions.get(key)}
            if change.item is None
            else {
                "op": "upsert",
                "element": change.item,
                "previewBase64": base64.b64encode(change.data).decode(),
                "expectedVersion": self.versions.get(key, 0),
            }
            for key, change in group
        ]
        try:
            results = await self.writer.batch(values)  # type: ignore[attr-defined]
        except aiohttp.ClientResponseError as exc:
            if exc.status >= 500 or exc.status in (408, 429):
                for _, change in group:
                    change.uncertain = True
                return
            if exc.status not in (400, 404, 405, 409, 413, 422):
                logger.warning("Mesh batch unavailable (%s)", exc.status)
                return
            for key, change in group:
                if self.pending.get(key) is change:
                    await self.write(key, change)
            return
        except (asyncio.CancelledError, aiohttp.ClientError, PublishDataError, TimeoutError) as exc:
            for _, change in group:
                change.uncertain = True
            if isinstance(exc, asyncio.CancelledError):
                raise
            logger.warning("Mesh batch unavailable, retrying")
            return
        for (key, change), result in zip(group, results, strict=True):
            if change.item is None:
                self.versions.pop(key, None)
            else:
                self.versions[key] = int(result["version"])
            self.acknowledge(key, change)

    async def write(self, key: str, change: Change) -> None:
        try:
            if change.item is None:
                await self.writer.remove(key, self.versions.get(key))  # type: ignore[attr-defined]
                self.versions.pop(key, None)
            else:
                self.versions[key] = await self.writer.commit(  # type: ignore[attr-defined]
                    change.item, change.data, self.versions.get(key, 0)
                )
        except aiohttp.ClientResponseError as exc:
            if exc.status == 409:
                change.uncertain = True
                try:
                    await self.resync()
                except (aiohttp.ClientError, TimeoutError):
                    logger.warning("Mesh resync unavailable, retrying")
                return
            if exc.status >= 500 or exc.status in (408, 429):
                change.uncertain = True
                return
            logger.warning("Mesh chunk unavailable (%s)", exc.status)
        except (asyncio.CancelledError, aiohttp.ClientError, PublishDataError, TimeoutError) as exc:
            change.uncertain = True
            if isinstance(exc, asyncio.CancelledError):
                raise
            logger.warning("Mesh chunk unavailable, retrying")
            return
        self.acknowledge(key, change)

    async def resync(self) -> None:
        rows = await self.writer.elements()  # type: ignore[attr-defined]
        current = {row["id"]: row for row in rows if row["id"].startswith("mesh:")}
        for key, change in list(self.pending.items()):
            row = current.get(key)
            if change.item is None:
                # A missing head already satisfies the remove. A different
                # live version belongs to a later writer and must survive.
                if (not row and change.uncertain) or (
                    row and key in self.versions and row["version"] != self.versions[key]
                ):
                    self.acknowledge(key, change)
            elif row and row.get("receivedMs") is not None:
                received = row["receivedMs"]
                offered = change.item["receivedMs"]
                if received > offered or (
                    received == offered and row.get("deviceMs") == change.item["deviceMs"]
                ):
                    self.acknowledge(key, change)
            change.uncertain = False
        self.versions = {key: row["version"] for key, row in current.items()}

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
