"""Living World data packets, v1. See docs/live-protocol.md."""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import NamedTuple


class Preset(NamedTuple):
    kbps: int
    poses: int
    height: int
    fps: int
    depth: int
    mesh: int
    raw: int


PRESETS = {
    "Idle": Preset(100, 10, 360, 1, 0, 0, 0),
    "Watch": Preset(1000, 30, 720, 10, 1, 0, 0),
    "Live": Preset(5000, 30, 1080, 30, 15, 1, 0),
    "Scan": Preset(5000, 30, 1080, 30, 15, 1, 1),
}


@dataclass
class Dial:
    base: str
    pin: str | None = None
    until: int = 0
    boost_until: int = 0

    def boost(self, now: int, duration: int) -> None:
        if type(duration) is int and duration > 0:
            self.boost_until = max(self.boost_until, now + min(duration, 15000))

    def step(self, ms: int, difference: float) -> str:
        if difference >= 12:
            self.until = ms + 8000
        if self.pin or self.base == "Scan":
            return self.pin or self.base
        if ms < self.until:
            return "Live"
        return "Watch" if self.base == "Idle" and ms < self.boost_until else self.base


def offset(sent: int, remote: int, received: int) -> float:
    return remote - (sent + received) / 2


KINDS = ("pose", "add", "update", "remove", "depth")


@dataclass
class Packet:
    kind: str
    ms: int
    values: tuple[float, ...] = ()
    anchor: int = 0
    color: int = 0
    indices: tuple[int, ...] = ()
    width: int = 0
    height: int = 0
    # Receiver metadata from the authenticated geometry.v1 envelope only.
    estimated: bool = False

    @property
    def topic(self) -> str:
        return self.kind if self.kind in ("pose", "depth") else "mesh"

    def encode(self) -> bytes:
        data = struct.pack("<BBQ", 1, KINDS.index(self.kind), self.ms)
        if self.kind == "pose":
            return data + struct.pack("<7f", *self.values)
        if self.kind == "depth":
            if self.width * self.height != len(self.indices):
                raise ValueError("depth size")
            data += struct.pack("<HH", self.width, self.height)
        else:
            data += struct.pack("<I", self.anchor)
            if self.kind == "remove":
                return data
            n = len(self.values) // 3
            if len(self.values) % 3 or len(self.indices) % 3 or any(i >= n for i in self.indices):
                raise ValueError("triangles")
            data += struct.pack(f"<IHH{3 * n}f", self.color, n, len(self.indices), *self.values)
        return data + struct.pack(f"<{len(self.indices)}H", *self.indices)

    @classmethod
    def decode(cls, data: bytes) -> Packet:
        version, k, ms = struct.unpack_from("<BBQ", data)
        if version != 1 or k >= len(KINDS):
            raise ValueError("unknown packet")
        result = cls(KINDS[k], ms)
        if k == 0:
            result.values = struct.unpack("<7f", data[10:])
        elif k == 4:
            result.width, result.height = struct.unpack_from("<HH", data, 10)
            result.indices = struct.unpack(f"<{result.width * result.height}H", data[14:])
        elif k == 3:
            (result.anchor,) = struct.unpack("<I", data[10:])
        else:
            result.anchor, result.color, n, count = struct.unpack_from("<IIHH", data, 10)
            result.values = struct.unpack_from(f"<{3 * n}f", data, 22)
            result.indices = struct.unpack(f"<{count}H", data[22 + 12 * n :])
            if count % 3 or any(i >= n for i in result.indices):
                raise ValueError("triangles")
        return result
