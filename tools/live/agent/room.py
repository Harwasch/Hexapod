"""LiveKit worker. Persist each revision before advertising it on v1 state."""

import asyncio
import json
import os
import struct
from collections import defaultdict, deque
from datetime import datetime
from typing import Any, Self

import aiohttp
import cv2
import numpy as np
from livekit import rtc

from agent.build import Data, element
from agent.geometry import Frame, Part
from agent.motion import Motion
from buildup.worker import intrinsics
from link import join, ms
from protocol import Packet
from register.check import drifted


class Room:
    def __init__(self, url: str):
        self.url = url.rstrip("/")
        self.rtc = rtc.Room()
        self.motion = Motion()
        self.mesh: dict[tuple[str, int], Packet] = {}
        self.poses: dict[str, deque[Packet]] = defaultdict(lambda: deque(maxlen=120))
        self.depth: dict[str, Packet] = {}
        self.lenses: dict[str, tuple[float, ...]] = {}
        self.stamps: dict[str, int] = {}
        self.roster: dict[str, Data] = {}
        self.retired: set[str] = set()
        self.frames: dict[str, deque[Frame]] = defaultdict(lambda: deque(maxlen=8))
        self.tasks: set[asyncio.Task[None]] = set()

    async def api(self, path: str, data: Data | None = None) -> Any:
        async with self.http.request(
            "GET" if data is None else "POST", self.url + path, json=data
        ) as r:
            r.raise_for_status()
            return await r.json()

    async def write(self, path: str, data: Data) -> None:
        rev = await self.api(path, data)
        if path == "/library/classes":
            return
        if path == "/library/instances":
            refs = [
                f"library/instances/{data['version']}/{data['id']}",
                *[v["frame"] for v in data["evidence"]],
            ]
            e = element(
                data["id"], data["className"], data["stage"], Part.load(data), "inferred", refs
            )
            data = {
                "op": "upsert",
                "element": {**e, "bounds": data["bounds"], "pose": data["pose"]},
            }
        if data["op"] == "upsert":
            data["element"].update(
                version=rev["version"], createdAt=rev["createdAt"], supersededAt=None
            )
        stamp = int(datetime.fromisoformat(rev["createdAt"]).timestamp() * 1000)
        delta = {**data, "ms": stamp, "version": rev["version"]}
        await self.rtc.local_participant.publish_data(
            json.dumps(delta), topic="state", reliable=True
        )

    def receive(self, p: rtc.DataPacket) -> None:
        if not p.participant or not p.participant.identity.startswith("sensor:"):
            return
        sid = p.participant.identity[7:]
        if sid in self.retired:
            return
        try:
            if p.topic == "frame":
                timing = json.loads(p.data)
                self.lenses.pop(sid, None)
                if "k" in timing:
                    self.lenses[sid] = tuple(intrinsics(timing) * [640, 360, 640, 360])
                self.stamps[sid] = int(timing["ms"])
                return
            if p.topic not in {"pose", "depth", "mesh"}:
                return
            packet = Packet.decode(p.data)
            if packet.topic != p.topic or not np.isfinite(packet.values).all():
                return
            if p.topic == "pose" and np.linalg.norm(packet.values[3:]) > 0:
                self.poses[sid].append(packet)
            elif p.topic == "depth":
                self.depth[sid] = packet
            elif packet.kind == "remove":
                self.mesh.pop((sid, packet.anchor), None)
            elif p.topic == "mesh":
                self.mesh[sid, packet.anchor] = packet
                self.motion.observe((sid, packet.anchor), packet, ms())
        except (KeyError, ValueError, TypeError, OverflowError, struct.error):
            return

    def refresh(self, sensors: list[Data]) -> None:
        current = {s["id"]: s for s in sensors}
        for sid in self.roster.keys() - current.keys():
            self.retired.add(sid)
            self.forget(sid)
        self.roster = current

    def leave(self, participant: rtc.RemoteParticipant) -> None:
        if participant.identity.startswith("sensor:"):
            self.forget(participant.identity[7:])

    def forget(self, sid: str) -> None:
        for key in list(self.mesh):
            if key[0] == sid:
                self.mesh.pop(key)
        self.frames.pop(sid, None)
        self.poses.pop(sid, None)
        self.depth.pop(sid, None)
        self.lenses.pop(sid, None)
        self.stamps.pop(sid, None)

    def subscribe(
        self,
        track: rtc.RemoteTrack,
        publication: rtc.RemoteTrackPublication,
        participant: rtc.RemoteParticipant,
    ) -> None:
        if participant.identity.startswith("sensor:") and track.kind == rtc.TrackKind.KIND_VIDEO:
            task = asyncio.create_task(self.video(participant.identity[7:], track))
            self.tasks.add(task)
            task.add_done_callback(self.tasks.discard)

    async def video(self, sid: str, track: rtc.RemoteTrack) -> None:
        stream = rtc.VideoStream(track, capacity=1, format=rtc.VideoBufferType.RGB24)
        last = 0
        try:
            async for event in stream:
                stamp = self.stamps.get(sid, 0)
                if stamp - last < 350 or sid not in self.roster:
                    continue
                info = self.roster[sid]
                if info.get("bridge"):
                    # Never put domestic camera frames into modeling history or evidence.
                    continue
                cal = info.get("calibration")
                frame = event.frame
                w, h = frame.width, frame.height
                if cal and (cal.get("registration") in ("lost", "drift") or cal["quality"] <= 0):
                    continue
                k: tuple[float, ...]
                if info["kind"] == "phone" and sid in self.lenses:
                    k = self.lenses[sid]
                elif cal:
                    fx, fy, cx, cy = cal["intrinsics"]
                    cw, ch = cal.get("resolution") or (w, h)
                    k = (fx * 640 / cw, fy * 360 / ch, cx * 640 / cw, cy * 360 / ch)
                elif info["simulated"] and info["kind"] == "phone":
                    k = (640 * 0.72, 640 * 0.72, 320.0, 180.0)
                else:
                    continue
                if info["kind"] == "tapo":
                    if not cal or cal.get("registration") != "registered":
                        continue
                    pose = tuple(cal["pose"])
                    if self.poses[sid] and drifted(
                        np.array(pose), np.array(self.poses[sid][-1].values)
                    ):
                        continue
                elif self.poses[sid]:
                    nearest = min(self.poses[sid], key=lambda p: abs(p.ms - stamp))
                    if abs(nearest.ms - stamp) > 200 and info["kind"] == "phone":
                        continue
                    pose = nearest.values
                elif cal:
                    pose = tuple(cal["pose"])
                else:
                    continue
                last = stamp
                image = cv2.resize(np.frombuffer(frame.data, np.uint8).reshape(h, w, 3), (640, 360))
                d = self.depth.get(sid)
                depth = None
                if d and abs(d.ms - stamp) < 100:
                    depth = np.array(d.indices).reshape(d.height, d.width)
                self.frames[sid].append(
                    Frame(f"{sid}:{stamp}", pose, k, image, depth, info["simulated"])
                )
        finally:
            await stream.aclose()

    async def __aenter__(self) -> Self:
        token = os.getenv("API_WRITE_TOKEN")
        self.http = aiohttp.ClientSession(
            headers={"Authorization": "Bearer " + token} if token else {}
        )
        try:
            grant = await self.api("/token", {"role": "worker"})
            self.refresh(await self.api("/sensors"))
            self.rtc.on("track_subscribed", self.subscribe)
            self.rtc.on("participant_disconnected", self.leave)
            self.rtc.on("data_received", self.receive)
            await join(self.rtc, grant, "agent")
        except BaseException:
            await self.http.close()
            raise
        return self

    async def __aexit__(self, *args: object) -> None:
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        await self.rtc.disconnect()
        await self.http.close()
