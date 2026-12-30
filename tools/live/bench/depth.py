"""Offline depth payload experiment. The current v1 decoder expects raw mm."""

import zlib

import numpy as np

from bench.scan import Frame, nearest


def encode(mm: np.ndarray) -> bytes:
    """One zlib stream per grid. Dimensions are carried separately.

    Drop the low bit of uint16 millimetres. Delta the resulting 2 mm
    counts left to right, starting each row from zero. Write each signed
    difference as two little-endian bytes, then compress at level 6.
    """
    if mm.dtype != np.uint16 or mm.ndim != 2:
        raise ValueError("expected a uint16 depth grid")
    counts = (mm >> 1).astype(np.int16)
    delta = np.diff(counts, axis=1, prepend=np.int16(0))
    return zlib.compress(delta.astype("<i2", copy=False).tobytes(), level=6)


def decode(payload: bytes, shape: tuple[int, int]) -> np.ndarray:
    """Inverse for locally encoded grids only."""
    delta = np.frombuffer(zlib.decompress(payload), "<i2").reshape(shape)
    return np.cumsum(delta, axis=1, dtype=np.uint16) * 2


def sample(frame: Frame, width: int) -> np.ndarray:
    """Nearest pixel centres on the 256×192 grid, including repeated source rows."""
    return nearest(frame.read(256, True), width)


def rims(mm: np.ndarray, trusted: np.ndarray, pixels: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Foreground rim loss in cm at depth steps and at missing-data borders.

    Look inward along rows and columns on a continuous run of at least
    four in-range returns. Count consecutive rejected pixels up to four,
    so a completely lost run gives a lower bound. Exclude image borders.
    """
    jumps, gaps = [], []
    z = mm.astype(np.int32)
    for grid, mask, focal in [(z, trusted, pixels[0]), (z.T, trusted.T, pixels[1])]:
        for direction in (1, -1):
            line = grid[:, ::direction]
            kept = mask[:, ::direction] > 0
            before, edge = line[:, :-4], line[:, 1:-3]
            step = before - edge >= 150
            start = (step | (before == 0)) & (edge >= 150) & (edge <= 3500)
            y, x = np.nonzero(start)
            patch = x[:, None] + np.arange(1, 5)
            run = line[y[:, None], patch]
            stable = (
                (run.min(axis=1) >= 150)
                & (run.max(axis=1) <= 3500)
                & (np.abs(np.diff(run, axis=1)) <= 50).all(axis=1)
            )
            lost = np.logical_and.accumulate(~kept[y[:, None], patch], axis=1).sum(axis=1)
            cm = lost * edge[y, x] / (10 * focal)
            jumps.append(cm[stable & step[y, x]])
            gaps.append(cm[stable & ~step[y, x]])
    return np.concatenate(jumps), np.concatenate(gaps)
