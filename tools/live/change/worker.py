"""The same observation path for hub frames and the three-camera replay."""

import asyncio
import json
import os
import struct
import tempfile
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import aiohttp
from livekit import rtc

from change.engine import Engine
from change.rebuild import conditional, displacement, intersects, moved_preview
from change.support import placed_chunk, support
from change.tiles import ChangeSignal, Tile, Tiles
from change.view import Frame, Renderer
from link import join
from movers.track import Tracker
from protocol import Packet
from refine import Scheduler, Signal
from supervisor.jobs import scene_job

Message = dict[str, Any]


def instant(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, UTC).isoformat(timespec="milliseconds")


def upsert(element: Message, ms: int) -> Message:
    return {"op": "upsert", "element": element, "effectiveAt": instant(ms)}


def event(kind: str, key: str, ms: int, **payload: Any) -> Message:
    return {
        "op": "event",
        "event": {"kind": kind, "elementRefs": [key], "time": instant(ms), "payload": payload},
    }


class ObservationTiles(Tiles):
    """A phone's y origin can put its ceiling in the furniture height range."""

    def __init__(self, tiles: list[Tile]):
        self.overhead = [part for t in tiles if t.name == "ceiling" for part in t.parts]
        super().__init__([t for t in tiles if t.name != "ceiling"])

    def refresh(self) -> None:
        super().refresh()
        # Keep renderer ids aligned with the change engine's active tile order.
        # Overhead geometry contributes depth but is never a movable object.
        self.boxes.extend(self.overhead)


class Reality:
    def __init__(self, tiles: Tiles, notify: Callable[[ChangeSignal], None] | None = None):
        self.renderer = Renderer(tiles)
        self.tracker = Tracker()
        self.engine = Engine(tiles, notify)
        self.tiles = tiles
        self.visible: dict[str, str] = {}
        self.previous_people: dict[str, str] = {}
        self.last = -1

    def step(self, ms: int, frames: list[Frame]) -> list[Message]:
        if ms <= self.last:
            return []
        self.last = ms
        recent = {f.sensor: f for f in frames if 0 <= ms - f.ms <= 150}
        views = [self.renderer.compare(f) for f in recent.values()]
        tracks = self.tracker.step(views, ms, self.tiles.shell)
        ops = []
        active = {t.key: t.kind for t in tracks}
        for key, kind in self.visible.items():
            if key not in active:
                ops.extend(
                    [
                        {"op": "remove", "id": key, "effectiveAt": instant(ms)},
                        event("lost", key, ms, label=kind, provenance="unknown"),
                    ]
                )
        for track in tracks:
            ops.append(upsert(track.element(ms, self.tiles.shell), ms))
            if track.key not in self.visible:
                ops.append(
                    event(
                        "entered",
                        track.key,
                        ms,
                        label=track.kind,
                        provenance="observed",
                        evidenceRefs=track.evidence,
                    )
                )
        self.visible = active
        change = self.engine.step(views, tracks, ms)
        if change:
            tile = change.after or change.before
            assert tile
            ops.append(
                upsert(tile.element(change.evidence, "inferred"), ms)
                if change.after
                else {"op": "remove", "id": tile.key, "effectiveAt": instant(ms)}
            )
            ops.append(
                event(
                    change.kind,
                    tile.key,
                    ms,
                    label=tile.name,
                    provenance="inferred",
                    affected=change.affected,
                    evidenceRefs=change.evidence,
                    current=change.after.element(change.evidence, "inferred")
                    if change.after
                    else None,
                    previous=change.before.element(change.evidence) if change.before else None,
                )
            )
        return ops


def delta(op: Message, revision: Message) -> Message:
    version = revision["version"]
    stamp = round(datetime.fromisoformat(revision["createdAt"]).timestamp() * 1000)
    data = {"ms": stamp, "op": op["op"], "version": version, "effectiveAt": revision["effectiveAt"]}
    if op["op"] == "upsert":
        data["element"] = {
            **op["element"],
            "createdAt": revision["effectiveAt"],
            "version": version,
            "supersededAt": None,
        }
    elif op["op"] == "remove":
        data["id"] = op["id"]
    elif op["op"] == "event":
        data["event"] = {**op["event"], "id": revision["eventId"], "version": version}
    return data


def predates(item: Message, event: Message) -> bool:
    # A newly observed surface already reflects older moves in this place.
    if item.get("createdAt") and event.get("time"):
        return datetime.fromisoformat(item["createdAt"]) <= datetime.fromisoformat(event["time"])
    return True


def unbundle(data: bytes) -> dict[int, bytes]:
    """A `/chunks` answer: u32 version, u32 length, then the bytes, in version order."""
    out: dict[int, bytes] = {}
    at = 0
    while at + 8 <= len(data):
        version, size = struct.unpack_from("<II", data, at)
        if at + 8 + size > len(data):
            break
        out[version] = data[at + 8 : at + 8 + size]
        at += 8 + size
    return out


class BaselinePending(ValueError):
    """A new scan has no measured floor yet."""


#: Surface pieces per request: the server's limit (scenes.py CHUNKS_MAX).
BUNDLE = 128
#: How long one read of the cameras serves everyone in this process.
ROSTER_S = 2.5
#: Seconds between two reads of everything in a place. A scanned place is over a megabyte.
ELEMENTS_S = 15.0
#: A deleted or moved scan can leave the version as it was.
ELEMENTS_MAX_S = 300.0


class Writer:
    def __init__(self, scene: str):
        self.scene = scene
        self.queue: Scheduler | None = None
        self.retry_at = 0.0
        token = os.getenv("API_WRITE_TOKEN")
        self.http = aiohttp.ClientSession(
            headers={"Authorization": "Bearer " + token} if token else {}
        )
        self.room = rtc.Room()
        self.chunks: dict[int, Packet | None] = {}
        self.reading = asyncio.Lock()
        self.known: tuple[float, list[Message], Mapping[str, str]] | None = None
        self.held: tuple[float, float, int, list[Message]] | None = None

    async def request(self, path: str, body: Any = None, method: str = "POST") -> Any:
        if path.partition("?")[0].endswith("/calibration"):
            self.known = None  # What we change must show in the next read.
        async with self.http.request(method, self.scene + path, json=body) as response:
            response.raise_for_status()
            return await response.json()

    async def sensors(self) -> tuple[list[Message], Mapping[str, str]]:
        """The place's cameras and the answer's headers. Observation, placement and alerts
        each ask every few seconds: they share one request, at most ROSTER_S old."""
        async with self.reading:
            clock = asyncio.get_running_loop().time
            if self.known is None or clock() - self.known[0] >= ROSTER_S:
                self.known = None
                began = clock()
                async with self.http.request("GET", self.scene + "/sensors") as response:
                    response.raise_for_status()
                    self.known = (began, await response.json(), response.headers)
            return self.known[1], self.known[2]

    async def elements(self) -> list[Message]:
        """Everything in the place, read again only once it changed."""
        clock = asyncio.get_running_loop().time
        if self.held is None or clock() - self.held[0] >= ELEMENTS_S:
            began = clock()
            # The version is read first: a change in between is read again, never missed.
            version = (await self.request("", method="GET"))["version"]
            read, rows = began, None
            if self.held and self.held[2] == version and began - self.held[1] < ELEMENTS_MAX_S:
                _, read, _, rows = self.held
            if rows is None:
                rows = await self.request("/elements", method="GET")
            self.held = (began, read, version, rows)
        return self.held[3]

    async def roster(self) -> tuple[list[Message], bool]:
        roster, headers = await self.sensors()
        return roster, headers.get("X-Live-People") == "on"

    async def connect(self, subscribe: bool = False) -> None:
        grant = await self.request("/token", {"role": "worker"})
        await join(self.room, grant, "change", rtc.RoomOptions(auto_subscribe=subscribe))

    async def mesh(self, snapshot: Message) -> list[Packet]:
        """The scene's stored mesh chunks (layer mesh), each read once per version."""
        rows = {
            e["version"]: e
            for e in snapshot["elements"]
            if e["layer"] == "mesh" and e["class"] == "chunk"
        }
        self.chunks = {v: p for v, p in self.chunks.items() if v in rows}
        missing = sorted(v for v in rows if v not in self.chunks)
        while missing:
            query = [("versions", str(v)) for v in missing[:BUNDLE]]
            async with self.http.get(self.scene + "/chunks", params=query) as r:
                r.raise_for_status()
                found = unbundle(await r.read())
            for version, data in found.items():
                if version not in rows:
                    continue
                try:
                    self.chunks[version] = placed_chunk(data, rows[version]["pose"])
                except (ValueError, struct.error):
                    self.chunks[version] = None  # Unreadable: asking again gives the same bytes.
            # Answers are in version order and stop at a size limit, so what follows the last
            # one is still to come. An absent earlier one is gone or its scan is hidden.
            last = max(found, default=missing[:BUNDLE][-1])
            missing = [v for v in missing if v > last]
        return [p for v in rows if (p := self.chunks.get(v))]

    async def load(self) -> Reality:
        snapshot = await self.request("/snapshot", method="GET")
        tiles = [
            Tile.read(e) for e in snapshot["elements"] if e["layer"] == "tiles" and e.get("parts")
        ]
        if not any(t.name == "floor" for t in tiles):
            if snapshot["scene"].get("stoppedAt") or any(
                scan.get("stoppedAt") for scan in snapshot.get("scans", [])
            ):
                # A phone scan has no tiles: fit them to its stored mesh chunks.
                tiles.extend(await asyncio.to_thread(support, await self.mesh(snapshot)))
            if not any(t.name == "floor" for t in tiles):
                raise BaselinePending("Observe requires a measured floor")
        reality = Reality(ObservationTiles(tiles))
        if self.queue is None:
            folder = Path(os.getenv("LIVE_STATE", tempfile.gettempdir()))
            self.queue = Scheduler(folder / f"refine-{UUID(self.scene.rsplit('/', 1)[1])}.sqlite")
        await self.refine(snapshot)
        for e in snapshot["elements"]:
            if e["layer"] == "live":
                previous = (
                    reality.previous_people if e.get("source") == "live-people" else reality.visible
                )
                previous[e["id"]] = e["class"]
        return reality

    @scene_job
    async def refine(self, snapshot: Message | None = None) -> None:
        queue = self.queue
        if not queue:
            return
        await queue.refresh(self.http, self.scene)
        if not queue.enabled:
            return
        snapshot = snapshot or await self.request("/snapshot", method="GET")
        events = [
            e
            for e in snapshot["events"]
            if e["kind"] == "moved" and e["payload"].get("current") and e["payload"].get("previous")
        ]
        tiles = {
            e["id"]: e
            for e in snapshot["elements"]
            if e["layer"] == "photo" and e["class"] == "spz"
        }
        for event_row in events:
            before, _ = displacement(event_row)
            for key, item in tiles.items():
                if predates(item, event_row) and intersects(item["bounds"], before.bounds):
                    queue.submit(Signal(key, event_row["version"], "disagreement"))
        while lease := queue.claim():
            ok = False
            try:
                item = tiles.get(lease.change.tile_id)
                if not item:
                    ok = True
                    continue
                async with self.http.get(
                    self.scene + "/previews/" + str(item["version"])
                ) as response:
                    response.raise_for_status()
                    blob = await response.read()
                dirty = False
                for row in events:
                    marker = "change:" + row["id"]
                    if (
                        not predates(item, row)
                        or marker in item["evidenceRefs"]
                        or row["version"] > lease.change.version
                    ):
                        continue
                    before, after = displacement(row)
                    if not intersects(item["bounds"], before.bounds):
                        continue
                    result = await asyncio.to_thread(moved_preview, blob, before, after)
                    if result:
                        blob, item["bounds"] = result
                        item["evidenceRefs"] = [*item["evidenceRefs"], marker]
                        dirty = True
                if dirty:
                    await self.commit([conditional(item, blob)])
                ok = True
            except (aiohttp.ClientError, TimeoutError, ValueError):
                self.retry_at = asyncio.get_running_loop().time() + 3
            finally:
                queue.finish(lease, committed=ok)

    @scene_job
    async def publish(self, ops: list[Message]) -> None:
        moves = [o["event"] for o in ops if o.get("event", {}).get("kind") == "moved"]
        if ops:
            await self.commit(ops)
        # Observations drive photo refinement. Only the model can revise its objects.
        if moves or (self.retry_at and asyncio.get_running_loop().time() >= self.retry_at):
            self.retry_at = 0.0
            await self.refine()

    async def commit(self, ops: list[Message]) -> None:
        revisions = await self.request("/versions/batch", ops)
        for op, rev in zip(ops, revisions, strict=True):
            await self.announce(op, rev)

    async def announce(self, op: Message, rev: Message) -> None:
        """Tell open viewers about a change the API has already committed."""
        packet = json.dumps(delta(op, rev), separators=(",", ":")).encode()
        if len(packet) > 15 * 1024:
            # The next version would otherwise look contiguous. Send a gap
            # hint so the viewer fetches the full committed tile by HTTP.
            packet = json.dumps(
                {
                    "op": "version",
                    "version": rev["version"],
                    "ms": delta(op, rev)["ms"],
                    "refresh": True,
                }
            ).encode()
        await self.room.local_participant.publish_data(packet, topic="state", reliable=True)

    async def close(self) -> None:
        if self.queue:
            self.queue.db.close()
        await self.room.disconnect()
        await self.http.close()
