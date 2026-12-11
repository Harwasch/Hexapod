"""The trampled-rows map: where the robot has walked, and from which frame."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np

# world/__init__.py imports bpy; trample.py itself is pure numpy, so load it on its own.
_spec = importlib.util.spec_from_file_location(
    "trample", Path(__file__).resolve().parents[1] / "world" / "trample.py"
)
assert _spec and _spec.loader
trample = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(trample)

SWATH = {"x0": -10.0, "x1": 10.0, "y0": -4.0, "y1": 4.0}
ROWS = [
    {"y": -2.0, "from": [-9.0, -2.0, 0.0], "to": [9.0, -2.0, 0.0]},
    {"y": 2.0, "from": [9.0, 2.0, 0.0], "to": [-9.0, 2.0, 0.0]},
]


def walk(n_frames: int, rows_done: float) -> tuple[list[int], np.ndarray]:
    """Roots for a robot that walks `rows_done` rows of ROWS evenly over n_frames."""
    roots = []
    for f in range(n_frames):
        p = rows_done * f / (n_frames - 1)
        k = min(int(p), len(ROWS) - 1)
        frac = p - k
        r = ROWS[k]
        x = r["from"][0] + (r["to"][0] - r["from"][0]) * frac
        roots.append([x, r["y"] + 0.3 * np.sin(f)])  # weaving off the line a little
    return list(range(n_frames)), np.array(roots)


def texel(extent, x, y):
    x0, y0, _w, _h = extent
    return int((y - y0) / trample.TEXEL), int((x - x0) / trample.TEXEL)


def test_progress_is_monotonic():
    _frames, roots = walk(50, 2.0)
    roots[20, 0] -= 3.0  # a step back
    p = trample.progress(ROWS, roots)
    assert np.all(np.diff(p) >= 0)
    assert p[0] == 0.0 and p[-1] == 2.0


def test_rows_are_walked_in_order_and_in_their_direction():
    frames, roots = walk(101, 2.0)
    data, ext = trample.walk_map(ROWS, frames, roots, SWATH)
    when = lambda x, y: data[texel(ext, x, y)][0]
    # Row 0 runs -x to +x over the first half, row 1 back over the second.
    assert when(-8.0, -2.0) < when(0.0, -2.0) < when(8.0, -2.0) < 50.5
    assert 50 <= when(8.0, 2.0) < when(0.0, 2.0) < when(-8.0, 2.0) <= 100
    # Halfway along row 0 at frame 25 (to within the texel's 0.25 m, about 0.35 frames).
    assert abs(when(0.0, -2.0) - 25.0) < 0.5
    # Stripe direction: row 0 toward +x, row 1 toward -x.
    assert data[texel(ext, 0.0, -2.0)][2] == 1.0
    assert data[texel(ext, 0.0, 2.0)][2] == 0.0


def test_band_is_on_the_row_and_gone_between_rows():
    frames, roots = walk(101, 2.0)
    data, ext = trample.walk_map(ROWS, frames, roots, SWATH)
    assert data[texel(ext, 0.0, -2.0)][1] == 1.0
    assert data[texel(ext, 0.0, 0.0)][1] == 0.0
    # Past the row ends and in the margin: nothing.
    assert data[texel(ext, 9.8, -2.0)][1] == 0.0


def test_unwalked_rows_never_trample():
    frames, roots = walk(51, 1.0)
    data, ext = trample.walk_map(ROWS, frames, roots, SWATH)
    assert data[texel(ext, 0.0, -2.0)][0] <= 50
    assert data[texel(ext, -8.0, 2.0)][0] == trample.NEVER
