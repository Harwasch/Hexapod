"""Per-place cache of immutable T2KF photo revisions. No disk or camera input."""

import asyncio
import struct
from collections import OrderedDict
from dataclasses import dataclass

import cv2
import numpy as np

from buildup.geometry import Frame
from buildup.places import unpack
from change.worker import Writer
from register.automatic import ScanSift, View, compact, reference
from register.retrieval import describe
from register.solve import gray
from register.surface import Patches

# Bound the JPEG hand-off between indexing and selection, and retain at most
# three disjoint shortlists of decoded photos. Only selected photos need SIFT.
PENDING_BYTES = 8 * 1024 * 1024
READY_LIMIT = 36
Key = tuple[int, bool]  # version, native depth mask
INVALID = (ValueError, struct.error, cv2.error, OSError)


@dataclass
class Features:
    """Keep geometry and descriptors when the large grayscale image ages out."""

    xyz: np.ndarray
    descriptors: np.ndarray
    patches: tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray | None] | None

    @classmethod
    def pack(cls, view: View) -> "Features":
        patch = view.patches
        return cls(
            view.xyz.copy(),
            compact(view.descriptors),
            (patch.xy, patch.world, patch.centre, patch.allowed) if patch else None,
        )

    def restore(self, frame: Frame) -> View:
        patch = Patches(gray(frame.rgb), *self.patches) if self.patches else None
        return View(self.xyz, self.descriptors.astype(np.float32, copy=False), patch)


class PhotoCache:
    """Owned by one placement worker, which is scoped to a single scene."""

    def __init__(self) -> None:
        self.rows: dict[int, dict] = {}
        self.index: dict[int, np.ndarray] = {}
        self.pending: OrderedDict[int, bytes] = OrderedDict()
        self.sparse: dict[int, ScanSift] = {}
        self.ready: OrderedDict[Key, View | None] = OrderedDict()
        self.cold: dict[Key, Features | None] = {}

    async def read(self, writer: Writer, version: int) -> bytes:
        async with writer.http.get(f"{writer.scene}/previews/{version}") as response:
            response.raise_for_status()
            return await response.read()

    async def scan(self, writer: Writer, *, excluded: set[str], rank: bool) -> None:
        elements = await writer.elements()
        # A scan outlives its roster entry. Builder.add can also publish
        # estimated browser geometry, which cannot anchor a camera.
        self.rows = {
            e["version"]: e
            for e in elements
            if e["class"] == "keyframe"
            and e["layer"] == "photo"
            and e.get("provenance") == "observed"
            and e["evidenceRefs"]
            and "estimated:true" not in e["evidenceRefs"]
            and e["evidenceRefs"][0] not in excluded
        }
        for version in self.index.keys() - self.rows.keys():
            del self.index[version]
            self.pending.pop(version, None)
        for version in self.sparse.keys() - self.rows.keys():
            del self.sparse[version]
        for store in (self.ready, self.cold):
            for key in list(store):
                if key[0] not in self.rows:
                    del store[key]
        if not rank:
            return
        # Incremental to leave time for placement within the 30 s worker tick.
        for version in sorted(self.rows.keys() - self.index.keys())[:12]:
            data = await self.read(writer, version)
            try:
                frame = await asyncio.to_thread(unpack, self.rows[version], data)
                self.index[version] = await asyncio.to_thread(describe, frame.rgb)
            except INVALID:
                self.index[version] = np.empty((0, 32), np.uint8)
                self.cold[version, True] = None
                continue
            self.pending[version] = data
            while sum(map(len, self.pending.values())) > PENDING_BYTES:
                self.pending.popitem(last=False)

    async def view(self, writer: Writer, version: int, robust: bool) -> View | None:
        key = version, robust
        if key in self.ready:
            self.ready.move_to_end(key)
            return self.ready[key]
        if key in self.cold and self.cold[key] is None:
            return None
        data = self.pending.pop(version, None)
        if data is None:
            data = await self.read(writer, version)
        try:
            frame = await asyncio.to_thread(unpack, self.rows[version], data)
            stored = self.cold.get(key)
            view: View | None
            if stored is not None:
                view = await asyncio.to_thread(stored.restore, frame)
                del self.cold[key]
            else:
                shared = self.sparse.setdefault(version, ScanSift())
                view = await asyncio.to_thread(reference, frame, robust_depth=robust, cached=shared)
                other = version, not robust
                if other in self.ready or other in self.cold:
                    del self.sparse[version]
        except INVALID:
            view = None
        self.ready[key] = view
        if len(self.ready) > READY_LIMIT:
            expired, old = self.ready.popitem(last=False)
            self.cold[expired] = Features.pack(old) if old else None
        return view
