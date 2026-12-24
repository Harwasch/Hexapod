import io
import struct

import numpy as np
from PIL import Image

from agent.evidence import LONGEST, decode


def keyframe(width: int, height: int) -> bytes:
    jpeg = io.BytesIO()
    Image.new("RGB", (width, height), (90, 120, 150)).save(jpeg, "JPEG")
    depth = np.full((60, 80), 1500, "<u2").tobytes()
    return struct.pack("<4sHH4f", b"T2KF", 80, 60, 0.68, 1.2, 0.5, 0.5) + depth + jpeg.getvalue()


def test_real_phone_photo_is_shrunk_and_keeps_normalized_intrinsics() -> None:
    row = {"id": "kf:s:1", "pose": [0, 0, 0, 0, 0, 0, 1], "evidenceRefs": ["s"]}
    frame = decode(row, keyframe(1080, 1920))
    h, w = frame.image.shape[:2]
    assert (w, h) == (round(1080 * LONGEST / 1920), LONGEST)
    assert np.allclose(frame.k, [0.68 * w, 1.2 * h, 0.5 * w, 0.5 * h], rtol=1e-6)


def test_corrected_sensor_pixels_are_not_turned_again() -> None:
    # The API serves landscape sensor pixels even when the phone pose is portrait.
    row = {"id": "kf:s:1", "pose": [0, 0, 0, 0, 0, -0.6, 0.8], "evidenceRefs": ["s"]}
    for width, height in [(640, 360), (1920, 1080)]:
        photo = Image.new("RGB", (width, height), "black")
        photo.paste("white", (0, 0, width // 2, height // 2))
        jpeg = io.BytesIO()
        photo.save(jpeg, "JPEG")
        header = keyframe(width, height)[: 24 + 2 * 60 * 80]
        image = decode(row, header + jpeg.getvalue()).image
        assert image.shape[:2] == (min(width, LONGEST) * 9 // 16, min(width, LONGEST))
        assert image[0, 0].min() == 255
        assert image[-1, -1].max() == 0
