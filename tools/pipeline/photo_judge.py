"""Score a surface against photos it never saw, without LiDAR.

The phone's LiDAR is coarser than its camera and disagrees with itself by a centimetre or
two, so it can say whether a room has the right size and no doubled wall, but not which of
two good surfaces is better. Photos can. A spot matched between two hidden photos is a
measurement: seen in the first photo, placed on the surface, it must land on its match in the
second. Where it misses, the miss splits in two:

- along the line of sight the surface is too near or too far (shape), and with enough
  sideways distance between the photos a pixel is worth a few millimetres;
- across it no surface could explain the miss (cameras).

Every method is given the same matches, and its hidden photos are placed on its own model in
the same way. A spot with no surface under it counts as a miss, never as missing data.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

F64 = npt.NDArray[np.float64]

#: Neighbouring depths further apart than this share are two surfaces: no blending there.
EDGE = 0.02
#: A match says something about millimetres only where a pixel is worth less than this: matches
#: are good to about half a pixel, so 5 mm can still be told.
SHARP_MM = 10.0


@dataclass(frozen=True)
class View:
    """A photo without lens distortion: `x_cam = r @ x_world + t`, pixel centres at whole
    numbers."""

    k: F64
    r: F64
    t: F64


@dataclass(frozen=True)
class Misses:
    """One row per match; NaN where there is no surface."""

    shape_px: F64  # along the line of sight, signed: positive where the surface is too far
    camera_px: F64  # across it
    shape_mm: F64
    mm_per_px: F64

    @property
    def total_px(self) -> F64:
        return np.asarray(np.hypot(self.shape_px, self.camera_px))


def surface_depth(depth: F64, at: F64) -> F64:
    """The surface's distance (camera z) at pixels `at` (N x 2); NaN where there is none."""
    height, width = depth.shape
    x, y = at[:, 0], at[:, 1]
    inside = (x >= 0) & (y >= 0) & (x <= width - 1) & (y <= height - 1)
    x0 = np.clip(np.floor(x), 0, width - 2).astype(np.int64)
    y0 = np.clip(np.floor(y), 0, height - 2).astype(np.int64)
    fx, fy = np.clip(x - x0, 0, 1), np.clip(y - y0, 0, 1)
    corners = np.stack(
        [depth[y0, x0], depth[y0, x0 + 1], depth[y0 + 1, x0], depth[y0 + 1, x0 + 1]], 1
    )
    weights = np.stack([(1 - fx) * (1 - fy), fx * (1 - fy), (1 - fx) * fy, fx * fy], 1)
    nearest = corners[np.arange(len(at)), weights.argmax(1)]
    smooth = (corners > 0).all(1) & (np.ptp(corners, axis=1) <= EDGE * nearest)
    # A plane is linear in 1/z on the image, not in z.
    blended = 1 / (weights / np.where(corners > 0, corners, np.inf).clip(1e-9)).sum(1).clip(1e-12)
    found = np.where(smooth, blended, nearest)
    return np.where(inside & (nearest > 0) & np.isfinite(nearest), found, np.nan)


def misses(depth: F64, first: View, second: View, matches: F64) -> Misses:
    """How far matches (N x 4: x, y in the first photo, x, y in the second) land from their
    partner, by way of the surface whose depth in the first photo is `depth` (metres)."""
    z = surface_depth(depth, matches[:, :2])
    rays = np.column_stack([matches[:, :2], np.ones(len(matches))]) @ np.linalg.inv(first.k).T
    turn = second.r @ first.r.T
    move = second.t - turn @ first.t
    seen = (rays * z[:, None]) @ turn.T + move
    pixels = seen @ second.k.T
    with np.errstate(invalid="ignore", divide="ignore"):
        ahead = np.where(pixels[:, 2] > 0, pixels[:, 2], np.nan)
        landed = pixels[:, :2] / ahead[:, None]
        # Where the landing spot moves when the surface moves away by one metre.
        push = rays @ turn.T @ second.k.T
        slide = (push[:, :2] - landed * push[:, 2:]) / ahead[:, None]
        pace = np.linalg.norm(slide, axis=1)
        along = slide / pace[:, None]
        off = landed - matches[:, 2:]
        shape = (off * along).sum(1)
        camera = off[:, 1] * along[:, 0] - off[:, 0] * along[:, 1]
        return Misses(shape, camera, 1000 * shape / pace, 1000 / pace)


def score(parts: list[Misses]) -> dict[str, float]:
    """Shares are of every match, so a hole can never raise them. Medians are of those with
    a surface; read them only beside `covered`."""
    if not parts:
        return {"matches": 0}
    total = np.concatenate([p.total_px for p in parts])
    shape = np.abs(np.concatenate([p.shape_px for p in parts]))
    camera = np.abs(np.concatenate([p.camera_px for p in parts]))
    mm = np.abs(np.concatenate([p.shape_mm for p in parts]))
    # A match with no surface has no `mm_per_px`; it stays in, as a miss.
    fine = ~(np.concatenate([p.mm_per_px for p in parts]) > SHARP_MM)
    held = np.isfinite(total)

    def share(values: F64, limit: float, among: npt.NDArray[np.bool_] | None = None) -> float:
        chosen = values if among is None else values[among]
        with np.errstate(invalid="ignore"):
            return round(100 * float(np.mean(chosen <= limit)), 1) if len(chosen) else 0.0

    def middle(values: F64) -> float:
        kept = values[np.isfinite(values)]
        return round(float(np.median(kept)), 2) if len(kept) else float("nan")

    return {
        "matches": len(total),
        "covered": round(100 * float(held.mean()), 1) if len(total) else 0.0,
        "within2px": share(total, 2),
        "within5px": share(total, 5),
        "shapePx": middle(shape),
        "cameraPx": middle(camera),
        "sharpMatches": int(np.count_nonzero(fine)),
        "within5mm": share(mm, 5, fine),
        "within10mm": share(mm, 10, fine),
        "shapeMm": middle(mm[fine]),
    }
