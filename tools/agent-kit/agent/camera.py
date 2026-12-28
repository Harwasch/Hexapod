"""The judge's input processing, without its scene-service dependencies."""

import io
import struct

import numpy as np
from PIL import Image

LONGEST = 1024


def bounded(blob: bytes) -> bytes:
    """Real phone keyframes carry photos past 1024 px. Intrinsics are normalized, so
    shrinking the JPEG keeps the camera model; the depth grid is untouched."""
    _, w, h = struct.unpack_from("<4sHH", blob)
    start = 24 + 2 * w * h
    with Image.open(io.BytesIO(blob[start:]), formats=["JPEG"]) as image:
        if max(image.size) <= LONGEST:
            return blob
        scale = LONGEST / max(image.size)
        size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
        out = io.BytesIO()
        image.convert("RGB").resize(size, Image.Resampling.LANCZOS).save(out, "JPEG", quality=92)
    return blob[:start] + out.getvalue()


def supported_depth(mm: np.ndarray) -> np.ndarray:
    """Require adjacent rays on the same surface. Never fill across a silhouette."""
    z = mm.astype(np.float32)
    valid = (z >= 150) & (z <= 10000)
    if min(z.shape) >= 3:
        padded = np.pad(z, 1, mode="edge")
        neighbours = np.lib.stride_tricks.sliding_window_view(padded, (3, 3))
        delta = abs(neighbours - z[..., None, None])
        local = delta < np.maximum(45, z * 0.045)[..., None, None]
        # Require support on opposing sides to reject mixed foreground/background returns.
        valid &= (local.sum((2, 3)) >= 5) & (
            (local[:, :, 0, 1] & local[:, :, 2, 1]) | (local[:, :, 1, 0] & local[:, :, 1, 2])
        )
        valid &= ~((neighbours > 0) & (delta > np.maximum(100, 0.09 * z)[..., None, None])).any(
            (2, 3)
        )
    return np.where(valid, mm, 0)
