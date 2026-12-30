"""Match tangent-plane patches from the daylight RGB-D scan to a fixed sensor."""

from dataclasses import dataclass

import cv2
import numpy as np

from buildup.geometry import Frame
from register.mesh import axes


def tangents(frame: Frame, xy: np.ndarray) -> np.ndarray:
    """World coordinates at the patch centre and one pixel right and down."""
    # Inverse axial depth is affine on a planar surface. Fit on the native
    # depth grid, keeping only samples on the centre's side of a depth edge.
    z = frame.depth.astype(float) * 0.001
    uv = (xy + 0.5) / frame.rgb.shape[1::-1]
    grid = uv * z.shape[::-1]
    index = grid.astype(int)
    windows = np.lib.stride_tricks.sliding_window_view(np.pad(z, 1), (3, 3))
    neighbours = windows[index[:, 1], index[:, 0]].reshape(-1, 9)
    central = neighbours[:, 4:5]
    support = abs(neighbours - central) < 0.05 * central
    y, x = np.mgrid[-1:2, -1:2]
    design = np.column_stack((np.ones(9), x.ravel(), y.ravel()))
    normal = design.T @ (support[..., None] * design)
    values = np.divide(1, neighbours, out=np.zeros_like(neighbours), where=support)
    # With fewer than five neighbours use a front-facing tangent at measured depth.
    good = support.sum(axis=1) >= 5
    coeff = np.zeros((len(xy), 3))
    coeff[:, 0] = values[:, 4]
    coeff[good] = np.linalg.solve(normal[good], (values[good] @ design)[..., None])[..., 0]
    sample = uv[:, None] + np.array([[0, 0], [1, 0], [0, 1]]) / frame.rgb.shape[1::-1]
    delta = sample * z.shape[::-1] - index[:, None] - 0.5
    inv_z = coeff[:, :1] + np.sum(coeff[:, None, 1:] * delta, axis=2)
    rays = np.dstack(((sample - frame.k[2:]) / frame.k[:2], np.ones_like(inv_z)))
    return (rays / np.maximum(inv_z[..., None], 0.01)) @ axes(frame.pose).T + frame.pose[:3]


@dataclass
class Patches:
    luma: np.ndarray
    xy: np.ndarray
    world: np.ndarray
    centre: np.ndarray
    allowed: np.ndarray | None

    @classmethod
    def prepare(
        cls, frame: Frame, luma: np.ndarray, mask: np.ndarray, allowed: np.ndarray | None
    ) -> "Patches | None":
        points = cv2.goodFeaturesToTrack(luma, 1200, 0.005, 12, mask=mask)
        if points is None:
            return None
        xy = points[:, 0].astype(float)
        return cls(luma, xy, tangents(frame, xy), frame.pose[:3], allowed)

    def align(
        self, projected: np.ndarray, image: np.ndarray, allowed: np.ndarray | None
    ) -> tuple[np.ndarray, np.ndarray]:
        # The two projected tangents give a local scan-to-camera Jacobian.
        # Ignore flipped, collapsed or very oblique patches.
        uv = projected[:, 0]
        jac = projected[:, 1:] - uv[:, None]
        area = np.linalg.det(jac)
        keep = ((uv >= 11) & (uv < np.array(image.shape[::-1]) - 11)).all(axis=1)
        keep &= (area > 0.025) & (np.sum(jac**2, axis=(1, 2)) < 12 * area)
        ids = np.flatnonzero(keep)
        if allowed is not None:
            x, y = np.rint(uv[ids]).astype(int).T
            ids = ids[allowed[y, x] != 0]
        grid = np.mgrid[-6:7, -6:7][::-1].reshape(2, -1).T
        coords = (self.xy[ids, None] + grid @ np.linalg.inv(jac[ids])).astype(np.float32)
        if self.allowed is not None and len(ids):
            # A warped template can be much larger than the sensor patch.
            clean = cv2.remap(self.allowed, coords, None, cv2.INTER_LINEAR).min(axis=1) == 255
            coords, ids = coords[clean], ids[clean]
        if not len(ids):
            return np.empty((0, 3)), np.empty((0, 2))
        templates = cv2.remap(self.luma, coords, None, cv2.INTER_LINEAR).reshape(-1, 13, 13)
        centres = np.rint(uv[ids]).astype(int)
        # Zero-mean normalized correlation tolerates local changes in gain
        # and offset. Search only four pixels around the geometric prediction.
        scores = np.array(
            [
                cv2.matchTemplate(
                    image[y - 10 : y + 11, x - 10 : x + 11], template, cv2.TM_CCOEFF_NORMED
                )
                for (x, y), template in zip(centres, templates, strict=True)
            ]
        )
        y, x = np.divmod(scores.reshape(len(ids), -1).argmax(1), 9)
        peak = scores[np.arange(len(ids)), y, x]
        good = (peak > 0.78) & (x > 0) & (x < 8) & (y > 0) & (y < 8)
        i = np.flatnonzero(good & (templates.std(axis=(1, 2)) > 6))
        x, y = x[i], y[i]

        def offset(left: np.ndarray, right: np.ndarray) -> np.ndarray:
            # Subpixel maximum of the parabola through three correlation samples.
            return 0.5 * (right - left) / np.maximum(2 * peak[i] - left - right, 1e-6)

        dx = offset(scores[i, y, x - 1], scores[i, y, x + 1])
        dy = offset(scores[i, y - 1, x], scores[i, y + 1, x])
        return self.world[ids[i], 0], centres[i] + np.column_stack((x + dx, y + dy)) - 4


def reliable(mm: np.ndarray) -> np.ndarray:
    """Reject unsupported native depth before enlargement hides thin geometry."""
    z = mm.astype(np.float32)
    kernel = np.ones((3, 3), np.uint8)
    span = cv2.dilate(z, kernel) - cv2.erode(z, kernel)
    valid = (z > 0) & (span < 0.05 * z)
    # Discard the outer depth band where registration of the sensors is weakest.
    h, w = z.shape
    y, x = max(1, h // 30), max(1, w // 30)
    valid[:y] = valid[-y:] = False
    valid[:, :x] = valid[:, -x:] = False
    return valid.astype(np.uint8) * 255
