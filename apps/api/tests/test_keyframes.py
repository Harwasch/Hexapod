"""Stored keyframes read back in sensor orientation and full range, never rewritten.

Office (2026-12-23): 42 of 45 video keyframes were portrait 640x1138 against
16:9 landscape intrinsics, and blown out (video-range decoding of 420f).
"""

import base64
import io
import math
import struct

import numpy as np
from fastapi.testclient import TestClient
from PIL import Image

from app.services import keyframes
from app.services.keyframes import READ_FIX_MARK, SENSOR_MARK, inverted, sensor_keyframe, upright

K = (0.679, 1.207, 0.503, 0.506)  # Office's normalized 16:9 intrinsics
# Held upright: the image's +X points down, so the phone published rotation 90.
PORTRAIT = [0, 0, 0, 0, 0, -math.sin(math.pi / 4), math.cos(math.pi / 4)]


def sensor_image() -> np.ndarray:
    rgb = np.full((360, 640, 3), 90, np.uint8)
    rgb[:120, :200] = (200, 60, 60)
    rgb[200:, 500:] = (60, 180, 70)
    return rgb


def blob(rgb: np.ndarray, k: tuple[float, ...] = K) -> bytes:
    jpeg = io.BytesIO()
    Image.fromarray(rgb).save(jpeg, "JPEG", quality=95)
    head = struct.pack("<4sHH4f", b"T2KF", 80, 60, *k) + struct.pack("<H", 2000) * 4800
    return head + jpeg.getvalue()


def image(patch: bytes) -> np.ndarray:
    return np.asarray(Image.open(io.BytesIO(patch[24 + 2 * 4800 :])).convert("RGB")).astype(int)


def stored_video(rgb: np.ndarray) -> np.ndarray:
    """The old worker: turned clockwise, video-range decoded, then 640 px wide."""
    turned = Image.fromarray(np.ascontiguousarray(np.rot90(legacy(rgb), -1)))
    return np.asarray(turned.resize((640, 1138), Image.Resampling.BILINEAR))


def legacy(rgb: np.ndarray) -> np.ndarray:
    """What the old worker stored: video-range decoding of full-range YCbCr."""
    ycc = np.asarray(Image.fromarray(rgb).convert("YCbCr")).astype(float)
    y, cb, cr = ycc[..., 0], ycc[..., 1] - 128, ycc[..., 2] - 128
    y = (y - 16) * 255 / 219
    cb, cr = cb * 255 / 224, cr * 255 / 224
    out = np.dstack((y + 1.402 * cr, y - 0.344136 * cb - 0.714136 * cr, y + 1.772 * cb))
    return np.clip(np.rint(out), 0, 255).astype(np.uint8)


def test_aspect_against_intrinsics() -> None:
    assert inverted(640, 1138, K) and not inverted(640, 360, K)
    assert not inverted(640, 1138, (1, 1, 0.5, 0.5))
    assert upright(PORTRAIT, True) == 90
    assert upright([0, 0, 0, 0, 0, math.sin(math.pi / 4), math.cos(math.pi / 4)], True) == 270
    assert upright([0, 0, 0, 0, 0, 1, 0], False) == 180


def test_old_video_keyframe_reads_landscape_and_unclipped() -> None:
    sensor = sensor_image()
    stored = blob(stored_video(sensor))
    fixed = sensor_keyframe(stored, "kf:phone:1798042441060", PORTRAIT)
    assert fixed[:24] == stored[:24] and READ_FIX_MARK in fixed[24 + 9600 : 24 + 9600 + 64]
    out = image(fixed)
    assert out.shape == (640, 1138, 3)  # landscape again, matching K
    out = np.asarray(Image.fromarray(out.astype(np.uint8)).resize((640, 360))).astype(int)
    assert np.abs(out[60, 100] - sensor[60, 100]).max() <= 6
    assert np.abs(out[300, 600] - sensor[300, 600]).max() <= 6
    assert np.abs(out[250, 300] - sensor[250, 300]).max() <= 3
    # Marked output passes through unchanged.
    assert sensor_keyframe(fixed, "kf:phone:1798042441060", PORTRAIT) == fixed


def test_correct_keyframes_pass_unchanged() -> None:
    start = blob(sensor_image())
    assert sensor_keyframe(start, "kf:phone:start0", PORTRAIT) is start
    still = blob(np.ascontiguousarray(sensor_image()[::2, ::2]))
    assert sensor_keyframe(still, "kf:phone:1798042441060", PORTRAIT) is still
    assert sensor_keyframe(b"not a keyframe", "kf:phone:1", PORTRAIT) == b"not a keyframe"
    # The fixed worker's video keyframes are marked and already right.
    worker = start[: 24 + 9600] + keyframes.mark(start[24 + 9600 :], SENSOR_MARK)
    assert sensor_keyframe(worker, "kf:phone:1798042441060", PORTRAIT) is worker
    # A turned image is turned back whatever wrote it, but keeps its colour.
    portrait_start = blob(np.ascontiguousarray(np.rot90(sensor_image(), -1)))
    out = image(sensor_keyframe(portrait_start, "kf:phone:start1", PORTRAIT))
    assert out.shape == (360, 640, 3) and np.abs(out[60, 100] - (200, 60, 60)).max() <= 4


def test_preview_endpoint_serves_sensor_pixels(client: TestClient) -> None:
    keyframes._cache.clear()
    root = "/api/v1/scenes"
    path = root + "/" + client.post(root, json={"name": "Office"}).json()["id"]
    stored = blob(stored_video(sensor_image()))
    element = {
        "id": "kf:phone:1798042441060",
        "class": "keyframe",
        "layer": "photo",
        "pose": PORTRAIT,
        "bounds": [0] * 6,
        "evidenceRefs": ["phone"],
        "provenance": "observed",
    }
    body = {
        "op": "upsert",
        "element": element,
        "previewBase64": base64.b64encode(stored).decode(),
        "expectedVersion": 0,
    }
    version = client.post(path + "/versions", json=body).json()["version"]
    full = client.get(f"{path}/previews/{version}").content
    assert image(full).shape == (640, 1138, 3)
    small = client.get(f"{path}/previews/{version}", params={"max": 320}).content
    assert image(small).shape == (180, 320, 3) and READ_FIX_MARK in small[9624 : 9624 + 64]
