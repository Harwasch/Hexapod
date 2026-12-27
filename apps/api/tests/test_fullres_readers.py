"""Keyframe readers accept Quality Fast's full-resolution photos (up to MAX_EDGE)."""

import io
import struct

import numpy as np
import pytest
from PIL import Image

from app.api.v1.places import thumbnail
from app.services.errors import InvalidInputError
from app.services.keyframes import MAX_EDGE
from app.services.relocalize import View

POSE = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0]


def patch(width: int, height: int) -> bytes:
    rng = np.random.default_rng(3)
    small = rng.integers(0, 255, (height // 16, width // 16, 3), dtype=np.uint8)
    image = Image.fromarray(small).resize((width, height), Image.Resampling.NEAREST)
    out = io.BytesIO()
    image.save(out, "JPEG", quality=90)
    depth = np.full((96, 128), 2000, "<u2")
    return (
        struct.pack("<4sHH4f", b"T2KF", 128, 96, 0.78, 1.39, 0.5, 0.5)
        + depth.tobytes()
        + (out.getvalue())
    )


def test_relocalization_reads_a_full_resolution_keyframe_at_1024() -> None:
    small = View.read(POSE, patch(1024, 576))
    full = View.read(POSE, patch(1920, 1080))
    assert len(full.surface) == len(small.surface) == 96 * 128
    assert len(full.descriptors) > 0
    with pytest.raises(ValueError, match="Oversized"):
        View.read(POSE, patch(MAX_EDGE + 32, 1152))


def test_thumbnails_of_full_resolution_keyframes() -> None:
    with Image.open(io.BytesIO(thumbnail(patch(1920, 1080)))) as image:
        assert image.size == (480, 270)
    with pytest.raises(InvalidInputError):
        thumbnail(patch(MAX_EDGE + 32, 1152))
