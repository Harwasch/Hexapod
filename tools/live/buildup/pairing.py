"""Find which frame notice a decoded phone video frame belongs to.

The phone's LiveKit Swift SDK (2.9.0, still true on main 2.21) sends no
per-frame user timestamp, and the receiver's `timestamp_us` does not follow
capture time (measured on a local LiveKit: 15 ms median, 44 ms p95 off, in
whole milliseconds). Pairing a decoded frame with the latest notice instead
put photos a frame or two away from their depth and pose (Office: best image
shift up to 40 px). Each notice now carries a `LumaPrint` of the exact pixels
handed to the encoder; the same print of the decoded frame identifies it.
"""

from __future__ import annotations

import base64
from collections.abc import Callable

import numpy as np

COLUMNS, ROWS = 32, 18
# Mean absolute difference in 8-bit luma. Through VP8 at 900 kbps the right
# notice scores about 0.2 and its neighbours 1/15 s apart in motion 1-8
# (measured through a local LiveKit, see tests/test_pairing.py).
MATCH = 3.0
# Another notice within max(TIE, best) of the best one is a tie. A tie more
# than one frame apart is dropped, unless the caller says the two captures
# had the same pose, when the choice makes no difference.
TIE = 0.5
TIE_MS = 40


def luma_print(y: np.ndarray) -> np.ndarray:
    """Mean of a 32 x 18 grid of cells, rounded like LiveLink's `LumaPrint.make`."""
    h, w = y.shape
    if w < COLUMNS or h < ROWS:
        raise ValueError("Plane smaller than the print grid")
    ys = np.arange(ROWS + 1) * h // ROWS
    xs = np.arange(COLUMNS + 1) * w // COLUMNS
    # Sum strips first so the intermediate is only ROWS x width.
    strips = np.add.reduceat(y, ys[:-1], axis=0, dtype=np.int64)
    sums = np.add.reduceat(strips, xs[:-1], axis=1)
    area = np.diff(ys)[:, None] * np.diff(xs)[None, :]
    return ((sums + area // 2) // area).astype(np.uint8)


def decode_print(data: object) -> np.ndarray | None:
    """The notice's base64 print, or None for an older phone or a malformed one."""
    if not isinstance(data, str) or len(data) != ROWS * COLUMNS * 4 // 3:
        return None
    try:
        raw = base64.b64decode(data, validate=True)
    except ValueError:
        return None
    if len(raw) != ROWS * COLUMNS:
        return None
    return np.frombuffer(raw, np.uint8).reshape(ROWS, COLUMNS)


def best(
    scores: list[tuple[int, float]],
    same: Callable[[int, int], bool] = lambda a, b: False,
    *,
    near: int | None = None,
) -> int | None:
    """The notice whose print matches, or None when nothing or more than one capture does."""
    if not scores:
        return None
    # Receiver time is noisy. Use it only to break ties, never to overrule
    # a better print. Without an anchor prefer the latest sensor time.
    target = max(t for t, _ in scores) if near is None else near
    stamp, score = min(scores, key=lambda s: (s[1], abs(s[0] - target), -s[0]))
    if score > MATCH:
        return None
    # A static sequence has no distinguishing print at all. A missing
    # pose anywhere in the history must not suppress the entire sequence.
    if all(s == score for _, s in scores):
        return stamp
    margin = score + max(TIE, score)
    if any(
        abs(other - stamp) > TIE_MS and s <= margin and not same(stamp, other)
        for other, s in scores
    ):
        return None
    return stamp
