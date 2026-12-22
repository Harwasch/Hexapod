"""Recheck mounts independently of the change engine's measured-floor requirement."""

import asyncio
import struct
from typing import Any

import aiohttp
import cv2
import numpy as np

from buildup.places import unpack
from change.worker import Writer
from link import ms
from register.automatic import SIZE, locate, reference


class Placement:
    def __init__(self) -> None:
        self.active: set[str] = set()
        self.latest: dict[str, tuple[int, np.ndarray]] = {}
        self.refs: dict[int, tuple[np.ndarray, np.ndarray] | None] = {}

    def offer(self, sid: str, rgb: np.ndarray, now: int) -> None:
        if sid in self.active:
            self.latest[sid] = now, cv2.resize(rgb, SIZE, interpolation=cv2.INTER_AREA)

    async def scan(self, writer: Writer, phones: set[str]) -> None:
        elements = await writer.request("/elements", method="GET")
        rows = sorted(
            (
                e
                for e in elements
                if e["class"] == "keyframe"
                and e["layer"] == "photo"
                and e["evidenceRefs"]
                and e["evidenceRefs"][0] in phones
            ),
            key=lambda e: e["version"],
        )
        if len(rows) > 12:
            rows = [rows[i] for i in np.linspace(0, len(rows) - 1, 12, dtype=int)]
        active = {r["version"] for r in rows}
        self.refs = {k: v for k, v in self.refs.items() if k in active}
        for row in rows:
            version = row["version"]
            if version in self.refs:
                continue
            async with writer.http.get(f"{writer.scene}/previews/{version}") as response:
                response.raise_for_status()
                data = await response.read()
            try:
                frame = unpack(row, data)
                self.refs[version] = await asyncio.to_thread(reference, frame)
            except (ValueError, struct.error, cv2.error, OSError):
                self.refs[version] = None

    async def tick(self, writer: Writer, roster: list[dict[str, Any]]) -> None:
        bridges = {s["id"]: s for s in roster if s.get("bridge") and s["kind"] == "tapo"}
        self.active = set(bridges)
        for stale in self.latest.keys() - self.active:
            del self.latest[stale]
        if not bridges:
            self.refs.clear()
            return
        phones = {s["id"] for s in roster if s["kind"] == "phone"}
        await self.scan(writer, phones)
        refs = [ref for ref in self.refs.values() if ref is not None]
        for sid, sensor in bridges.items():
            sample = self.latest.pop(sid, None)
            if not sample or ms() - sample[0] > 3500:
                continue
            prior = sensor.get("calibration")
            result = await asyncio.to_thread(locate, refs, sample[1], prior)
            # A stable mount shouldn't append identical history indefinitely.
            if (
                prior
                and prior["registration"] == result["registration"]
                and not result["method"].endswith("/drift")
            ):
                continue
            await writer.request(f"/sensors/{sid}/calibration", result, method="PUT")

    async def follow(self, writer: Writer) -> None:
        while True:
            try:
                async with asyncio.timeout(30):
                    await self.tick(writer, await writer.request("/sensors", method="GET"))
            except (aiohttp.ClientError, OSError, TimeoutError, ValueError, cv2.error):
                # The next tick reads a fresh roster, including concurrent deletions.
                self.latest.clear()
            await asyncio.sleep(4)
