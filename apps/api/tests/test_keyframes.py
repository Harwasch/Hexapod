"""Stored keyframes read back in sensor orientation and full range, never rewritten.

Office (2026-12-23): 42 of 45 keyframes were portrait 640x1138 against
16:9 landscape intrinsics, and blown out (video-range decoding of 420f).
"""

import base64
import io
import math
import struct
from functools import partial
from uuid import UUID

import numpy as np
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy.orm import Session

from app.api.v1.places import baseline
from app.services import keyframes
from app.services.keyframes import READ_FIX_MARK, SENSOR_MARK, inverted, sensor_keyframe, upright
from app.services.place_lod import small_keyframe

K = (0.679, 1.207, 0.503, 0.506)  # Office's normalized 16:9 intrinsics
# Held upright: the image's +X points down, so the phone published rotation 90.
PORTRAIT = [0, 0, 0, 0, 0, -math.sin(math.pi / 4), math.cos(math.pi / 4)]


def sensor_image() -> np.ndarray:
    rgb = np.full((360, 640, 3), 90, np.uint8)
    rgb[:120, :200] = (200, 60, 60)
    rgb[200:, 500:] = (60, 180, 70)
    return rgb


def blob(rgb: np.ndarray, k: tuple[float, ...] = K, quality: int = 95) -> bytes:
    jpeg = io.BytesIO()
    Image.fromarray(rgb).save(jpeg, "JPEG", quality=quality)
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


def test_old_video_keyframe_reads_in_sensor_space() -> None:
    sensor = sensor_image()
    stored = blob(stored_video(sensor), quality=88)
    fixed = sensor_keyframe(stored, "kf:phone:1798042441060", PORTRAIT)
    assert fixed[:24] == stored[:24] and READ_FIX_MARK in fixed[24 + 9600 : 24 + 9600 + 64]
    out = image(fixed)
    assert out.shape == sensor.shape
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


def test_ambiguous_images_keep_their_pixels() -> None:
    for patch in (
        blob(sensor_image()),  # 640 wide, but not the old worker's JPEG encoder
        blob(np.zeros((640, 640, 3), np.uint8), quality=88),
        blob(sensor_image(), (1, 1, 0.5, 0.5), quality=88),
    ):
        assert sensor_keyframe(patch, "kf:phone:123", [0, 0, 0, 0, 0, 1, 0]) is patch


def test_legacy_rotations_and_clipping() -> None:
    rgb = sensor_image()
    rgb[140:180] = 255
    poses: list[list[float]] = [
        [0, 0, 0, 0, 0, 0, 1],
        PORTRAIT,
        [0, 0, 0, 0, 0, 1, 0],
        [0, 0, 0, 0, 0, math.sqrt(0.5), math.sqrt(0.5)],
    ]
    for turns, pose in enumerate(poses):
        shown = Image.fromarray(np.rot90(legacy(rgb), -turns))
        if turns % 2:
            shown = shown.resize((640, 1138))
        stored = blob(np.asarray(shown), quality=88)
        out = image(sensor_keyframe(stored, "kf:p:123", pose))
        assert np.abs(out[60, 100] - rgb[60, 100]).max() <= 6
        # All input whites above the clipping point have collapsed to one value.
        assert tuple(out[160, 320]) == (235, 235, 235)


def video_revision() -> dict[str, object]:
    stored = blob(stored_video(sensor_image()), quality=88)
    element = {
        "id": "kf:phone:1798042441060",
        "class": "keyframe",
        "layer": "photo",
        "pose": PORTRAIT,
        "bounds": [0] * 6,
        "evidenceRefs": ["phone"],
        "provenance": "observed",
    }
    return {
        "op": "upsert",
        "element": element,
        "previewBase64": base64.b64encode(stored).decode(),
        "expectedVersion": 0,
    }


def test_preview_endpoint_serves_sensor_pixels(client: TestClient, db: Session) -> None:
    keyframes._cache.clear()
    root = "/api/v1/scenes"
    path = root + "/" + client.post(root, json={"name": "Office"}).json()["id"]
    version = client.post(path + "/versions", json=video_revision()).json()["version"]
    full = client.get(f"{path}/previews/{version}").content
    views = baseline(db, UUID(path.rsplit("/", 1)[1]))
    assert [view.patch for view in views] == [full]
    assert image(full).shape == (360, 640, 3)
    cover = client.get(f"{path}/thumbnail/{version}")
    assert Image.open(io.BytesIO(cover.content)).size == (480, 270)
    small = client.get(f"{path}/previews/{version}", params={"max": 320}).content
    assert image(small).shape == (180, 320, 3) and READ_FIX_MARK in small[9624 : 9624 + 64]
    assert client.get(f"{path}/previews/{version}", params={"max": 160}).content != small
    assert client.get(f"{path}/previews/{version}").content == full


def test_thumbnail_cache_separates_revisions_and_marks() -> None:
    keyframes._cache.clear()
    head = 24 + 9600
    original = blob(sensor_image())

    for version, mark in enumerate((SENSOR_MARK, READ_FIX_MARK), start=1):
        patch = original[:head] + keyframes.mark(original[head:], mark)
        key = ("place", version, 160)
        small = keyframes.variant(key, patch, partial(small_keyframe, patch, 160))
        assert keyframes.comment(small[head:]) == mark
        assert keyframes.variant(key, patch, lambda: original) is small
    oversized = blob(np.zeros((1, keyframes.MAX_EDGE + 1, 3), np.uint8))
    assert small_keyframe(oversized, 320) is oversized
