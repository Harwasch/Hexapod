"""ATX1 codec shared by the renderer and the sandbox's standard-library Python."""

import math
import struct
import zlib
from dataclasses import dataclass

HEADER = struct.Struct("<4s4H11d")


@dataclass
class Patch:
    w: int
    h: int
    width: int
    height: int
    pose: tuple[float, ...]
    k: tuple[float, ...]
    depth: list[int]
    mask: bytearray
    rgb: bytes

    def pack(self) -> bytes:
        return b"".join(
            (
                HEADER.pack(b"ATX1", self.w, self.h, self.width, self.height, *self.pose, *self.k),
                struct.pack(f"<{len(self.depth)}H", *self.depth),
                self.mask,
                zlib.compress(self.rgb),
            )
        )

    @classmethod
    def unpack(cls, raw: bytes) -> "Patch":
        if not HEADER.size <= len(raw) <= 1_000_000:
            raise ValueError("Invalid photo size")
        magic, w, h, width, height, *camera = HEADER.unpack_from(raw)
        if (
            magic != b"ATX1"
            or not (2 <= w <= 160 and 2 <= h <= 120)
            or not (1 <= width <= 1920 and 1 <= height <= 1920 and width * height <= 2073600)
            or not all(math.isfinite(x) and abs(x) <= 1e7 for x in camera)
            or not any(camera[3:7])
            or min(camera[7:9]) < 1
        ):
            raise ValueError("Invalid photo camera")
        start = HEADER.size + 2 * w * h
        end = start + (w - 1) * (h - 1)
        mask = bytearray(raw[start:end])
        if end >= len(raw) or not any(mask) or max(mask) > 3:
            raise ValueError("Invalid face mask")
        depth = list(struct.unpack_from(f"<{w * h}H", raw, HEADER.size))
        size = width * height * 3
        stream = zlib.decompressobj()
        try:
            rgb = stream.decompress(raw[end:], size + 1)
        except zlib.error as exc:
            raise ValueError("Invalid texture") from exc
        if len(rgb) != size or not stream.eof or stream.unused_data:
            raise ValueError("Invalid texture length")
        return cls(w, h, width, height, tuple(camera[:7]), tuple(camera[7:]), depth, mask, rgb)
