"""Lossless HXDP and legacy phone rasters for the bundle validator and image readers."""

import struct
import zlib
from pathlib import Path

import numpy as np
import numpy.typing as npt


def plane(
    path: Path, width: int, height: int, *, confidence: bool, inventory_size: int | None = None
) -> bytes:
    """Validate one raster and return packed rows. Skip legacy I/O for inventory checks."""
    compressed = path.suffix in (".f32z", ".u8z")
    stride = 1 if confidence else (4 if compressed or path.suffix == ".f32" else 2)
    expected = width * height * stride
    size = path.stat().st_size if inventory_size is None else inventory_size
    if not compressed:
        if size != expected:
            raise ValueError(
                f"depth reference wrong size: {path.name}; expected={expected}, inventoried={size}"
            )
        return path.read_bytes() if inventory_size is None else b""

    # Bound input before reading, and output even for a dishonest header.
    if (
        not (1 <= width <= 4096 and 1 <= height <= 4096)
        or size > expected + expected // 8 + 128
        or path.suffix != (".u8z" if confidence else ".f32z")
    ):
        raise ValueError(f"invalid compressed depth reference: {path.name}")
    data = path.read_bytes()
    kind, shuffle = (2, 0) if confidence else (1, 1)
    header = struct.pack("<4sBBBBHH", b"HXDP", 1, kind, shuffle, 0, width, height)
    if not data.startswith(header):
        raise ValueError(f"invalid depth header: {path.name}")
    stream = zlib.decompressobj(wbits=-15)
    try:
        raw = stream.decompress(data[len(header) :], expected + 1)
    except zlib.error as exc:
        raise ValueError(f"invalid depth deflate: {path.name}") from exc
    if len(raw) != expected or not stream.eof or stream.unused_data:
        raise ValueError(f"invalid depth stream length: {path.name}")
    if confidence or inventory_size is not None:
        return raw
    return np.frombuffer(raw, dtype=np.uint8).reshape(4, -1).T.tobytes()


def metres(path: Path, width: int, height: int) -> npt.NDArray[np.float32]:
    raw = plane(path, width, height, confidence=False)
    dtype = "<f4" if path.suffix in (".f32z", ".f32") else "<f2"
    z = np.frombuffer(raw, dtype=dtype).astype(np.float32, copy=False)
    return z.reshape(height, width)
