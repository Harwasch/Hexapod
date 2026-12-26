"""Reference HXDP encoder and reproducible simulated scan. Run with --golden to write fixtures."""

import argparse
import struct
import sys
import time
import zlib
from pathlib import Path

import numpy as np

GOLDEN = Path(__file__).resolve().parents[3] / "apps/ios/Fixtures/depth"
BITS = (0x7FC12345, 0x80000000, 0x40800001, 0, 1, 0x7F800000, 0xFF800000, 0x7F812345, 0x3F800000)
MASK = bytes([0, 0, 2, 0, 1, 1, 0, 0, 2])


def encode(raw: bytes, width: int, height: int, *, confidence: bool = False) -> bytes:
    kind, shuffle = (2, 0) if confidence else (1, 1)
    header = struct.pack("<4sBBBBHH", b"HXDP", 1, kind, shuffle, 0, width, height)
    if shuffle:
        raw = b"".join(raw[i::4] for i in range(4))
    return header + zlib.compress(raw, level=5, wbits=-15)


def golden() -> dict[str, bytes]:
    return {
        "depth.f32z": encode(struct.pack("<9I", *BITS), 3, 3),
        "depth.u8z": encode(MASK, 3, 3, confidence=True),
    }


def bench() -> None:
    w, h, minutes, fps = 256, 192, 4, 5
    frames = minutes * 60 * fps
    pixels = frames * w * h
    video = 55_000_000 * minutes * 60 // 8
    rng = np.random.default_rng(743)
    y, x = np.indices((h, w))
    depth_bytes = confidence_bytes = elapsed = 0
    for frame in range(frames):
        # Moving past a slanted wall, floor and foreground panel. Independent
        # 1 cm Gaussian noise, low-confidence edges and scattered missing returns.
        shift = 36 * np.sin(frame / 90)
        z = np.minimum(4.5 + (x + shift) * 0.005, 7.5 - y * 0.03)
        panel = (np.abs(x - 120 - shift) < 38) & (y > 48) & (y < 146)
        z[panel] = 1.8 + 0.002 * y[panel]
        z += rng.normal(0, 0.01, z.shape)
        p = rng.random(z.shape)
        edge = np.abs(np.diff(z, axis=1, prepend=0)) > 0.1
        c = np.where(edge | (p < 0.15), 1, 2).astype("u1")
        c[p < 0.04] = 0
        z[p < 0.04] = 0
        z[p < 0.02] = np.nan
        raw, mask = z.astype("<f4").tobytes(), c.tobytes()
        start = time.perf_counter_ns()
        depth_bytes += len(encode(raw, w, h))
        confidence_bytes += len(encode(mask, w, h, confidence=True))
        elapsed += time.perf_counter_ns() - start
    after = depth_bytes + confidence_bytes
    sys.stdout.write(
        f"Simulated {frames} frames, {w}x{h}, {fps} Hz. Python zlib {zlib.ZLIB_RUNTIME_VERSION}"
        f" level 5: {elapsed / frames / 1e6:.3f} ms/frame (both encodes).\n"
        f"Encoded depth {depth_bytes} B, confidence {confidence_bytes} B, HEVC {video} B.\n"
        "Payload only. Ratios are before / after.\n"
    )
    for label, size in [
        ("2 x f32 + u8", pixels * 9),
        ("2 x (f32 + u8)", pixels * 10),
        ("2 x (f16 + u8) branch", pixels * 6),
        ("1 x (f32 + u8) uncompressed", pixels * 5),
        ("HXDP", after),
    ]:
        sys.stdout.write(
            f"{label}: {size} B, {size / minutes / 1e6:.2f} MB/min ({size / after:.2f}x), "
            f"with HEVC {size + video} B, {(size + video) / minutes / 1e6:.2f} MB/min "
            f"({(size + video) / (after + video):.2f}x)\n"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--golden", action="store_true")
    if parser.parse_args().golden:
        GOLDEN.mkdir(exist_ok=True)
        for name, data in golden().items():
            (GOLDEN / name).write_bytes(data)
    else:
        bench()
