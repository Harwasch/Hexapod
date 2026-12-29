"""Read stored T2KF keyframes in the camera's own orientation and colour.

Keyframe pixels must match their intrinsics and depth grid (sensor space).
Video keyframes written before the worker fix (tools/live buildup, 2026-12-23)
broke that in two ways, and are corrected here on read, never rewritten:

- LiveKit delivered the phone's video already turned by its rotation
  metadata, so a phone held upright stored a portrait JPEG against landscape
  intrinsics (Office: 42 of 45 keyframes, 640x1138 against 16:9).
- LiveKit's RGB conversion read ARKit's full-range YCbCr as video range,
  clipping highlights and boosting colour.

Keyframes the worker wrote right carry `SENSOR_MARK` in a JPEG comment and
pass unchanged; ones corrected here carry `READ_FIX_MARK`, so the viewer can
tell that anything fitted from the stored pixels (the first splat tile) is
wrong. The phone's own startup views and 320 px stills need no range fix.
"""

import io
import math
import re
import struct
from collections import OrderedDict
from collections.abc import Callable, Sequence
from threading import Lock

import numpy as np
from PIL import Image, JpegImagePlugin

SENSOR_MARK = b"T2KF sensor full-range"
READ_FIX_MARK = SENSOR_MARK + b" on read"
# Old video keyframes: `kf:<sensor>:<device ms>`, resized by the worker to 640 px wide.
_VIDEO_ID = re.compile(r"kf:[^:]+:\d+")
_VIDEO_WIDTH = 640
MAX_EDGE = 2048
# First row of the libjpeg quality-88 luminance table used by Frame.patch.
# Width and numeric ID alone also match some phone JPEGs.
_WORKER_LUMA = [4, 3, 2, 4, 6, 10, 12, 15]


def _range_fix() -> np.ndarray:
    """RGB decoded as BT.601 video range, back to the full-range RGB it was.

    Re-derive the YCbCr the decoder read (the video-range forward matrix), then
    decode it as full range. Clipped detail is lost. Neutral 0 and 255 map to 16 and 235.
    """
    kr, kb = 0.299, 0.114
    kg = 1 - kr - kb
    rgb_to_ycc = np.array(
        [
            [kr, kg, kb],
            [-kr / (2 - 2 * kb), -kg / (2 - 2 * kb), 0.5],
            [0.5, -kg / (2 - 2 * kr), -kb / (2 - 2 * kr)],
        ]
    )
    # Video range: Y' = 16 + 219 Y, C = 128 + 224 C (on 0-255 codes).
    video = np.diag([219 / 255, 224 / 255, 224 / 255]) @ rgb_to_ycc
    full = np.linalg.inv(rgb_to_ycc) @ video
    offset = np.linalg.inv(rgb_to_ycc) @ np.array([16.0, 0.0, 0.0])
    return np.column_stack((full, offset))


RANGE_FIX = tuple(_range_fix().ravel())
_cache: OrderedDict[tuple[str, int, int], bytes] = OrderedDict()
_lock = Lock()
_CACHE_BYTES = 48 * 1024 * 1024


def inverted(width: int, height: int, k: Sequence[float]) -> bool:
    """The image is turned 90 degrees from the camera its normalized intrinsics describe."""
    expected = math.log(k[1] / k[0])
    actual = math.log(width / height)
    return abs(expected) > 0.15 and abs(actual + expected) < abs(actual - expected)


def upright(pose: Sequence[float], turned: bool) -> int:
    """The phone's clockwise video rotation (`PreviewRotation.degrees`) from gravity.

    Same rule as tools/live `buildup.geometry.upright`: world up along the
    image's +X picks 90 or 270 for a turned image, else 0 or 180.
    """
    x, y, z, w = (float(v) for v in pose[3:7])
    n = math.sqrt(x * x + y * y + z * z + w * w) or 1.0
    x, y, z, w = x / n, y / n, z / n, w / n
    up_x = 2 * (x * y + w * z)  # rotation matrix [1][0]
    up_y = 1 - 2 * (x * x + z * z)  # rotation matrix [1][1]
    if turned:
        return 270 if up_x > 0 else 90
    return 180 if up_y < -abs(up_x) else 0


def turn_upright(pose: Sequence[float]) -> int:
    """Clockwise degrees that stand a sensor-space image up, from gravity.

    A phone records its sensor's landscape frame however it is held. Unlike `upright`,
    this looks at the pixels as stored, so all four quarters are possible.
    """
    x, y, z, w = (float(v) for v in pose[3:7])
    n = math.sqrt(x * x + y * y + z * z + w * w) or 1.0
    x, y, z, w = x / n, y / n, z / n, w / n
    up_x = 2 * (x * y + w * z)
    up_y = 1 - 2 * (x * x + z * z)
    if abs(up_x) > abs(up_y):
        return 270 if up_x > 0 else 90
    return 180 if up_y < 0 else 0


def comment(jpeg: bytes) -> bytes | None:
    """Our sensor comment, when the JPEG carries one right after SOI."""
    if jpeg[2:4] != b"\xff\xfe" or len(jpeg) < 6:
        return None
    (size,) = struct.unpack_from(">H", jpeg, 4)
    text = jpeg[6 : 4 + size]
    return text if text.startswith(SENSOR_MARK) else None


def marked(jpeg: bytes) -> bool:
    return comment(jpeg) is not None


def mark(jpeg: bytes, text: bytes = SENSOR_MARK) -> bytes:
    segment = b"\xff\xfe" + struct.pack(">H", len(text) + 2) + text
    return jpeg[:2] + segment + jpeg[2:]


def sensor_keyframe(patch: bytes, element_id: str | None, pose: Sequence[float] | None) -> bytes:
    """`patch` with its JPEG in sensor orientation and full range. Anything else unchanged."""
    try:
        tag, w, h, *k = struct.unpack_from("<4sHH4f", patch)
        head = 24 + 2 * w * h
        if (
            tag != b"T2KF"
            or not 0 < w <= 160
            or not 0 < h <= 120
            or head >= len(patch)
            or not all(map(math.isfinite, k))
            or min(k[:2]) <= 0
        ):
            return patch
        jpeg = patch[head:]
        if marked(jpeg):
            return patch
        with Image.open(io.BytesIO(jpeg), formats=["JPEG"]) as image:
            if max(image.size) > MAX_EDGE:
                return patch
            turned = inverted(image.width, image.height, k)
            video = (
                element_id is not None
                and _VIDEO_ID.fullmatch(element_id) is not None
                and image.width == _VIDEO_WIDTH
                and abs(math.log(k[1] / k[0])) > 0.15
                and abs(math.log(image.width / image.height)) > 0.15
                and isinstance(image, JpegImagePlugin.JpegImageFile)
                and "jfif" in image.info
                and image.quantization.get(0, [])[:8] == _WORKER_LUMA
            )
            if not (turned or video):
                return patch
            if video and turned:
                # The old worker enlarged a 360x640 frame to 640x1138. Restore
                # the sensor resolution before View.read's 1024 px size check.
                image.thumbnail((_VIDEO_WIDTH, _VIDEO_WIDTH))
            rgb = image.convert("RGB")
    except (struct.error, OSError, ValueError, Image.DecompressionBombError):
        return patch
    degrees = (
        upright(pose, turned) if pose is not None and len(pose) >= 7 else (90 if turned else 0)
    )
    if degrees:
        rgb = rgb.rotate(degrees, expand=True)
    if video:
        # Pillow applies the affine transform without full-frame float arrays.
        rgb = rgb.convert("RGB", RANGE_FIX)
    buffer = io.BytesIO()
    rgb.save(buffer, "JPEG", quality=90)
    return patch[:head] + mark(buffer.getvalue(), READ_FIX_MARK)


def cached(
    key: tuple[str, int], patch: bytes, element_id: str | None, pose: Sequence[float] | None
) -> bytes:
    return variant((*key, 0), patch, lambda: sensor_keyframe(patch, element_id, pose))


def peek(key: tuple[str, int, int]) -> bytes | None:
    """A variant already built, without the stored patch: a hit needs no blob read."""
    with _lock:
        hit = _cache.get(key)
        if hit is not None:
            _cache.move_to_end(key)
        return hit


def variant(key: tuple[str, int, int], patch: bytes, build: Callable[[], bytes]) -> bytes:
    """Share one byte budget across immutable scene/version/longest-edge variants."""

    with _lock:
        hit = _cache.get(key)
        if hit is not None:
            _cache.move_to_end(key)
            return hit
    out = build()
    if out is patch:
        return out
    with _lock:
        _cache[key] = out
        while sum(map(len, _cache.values())) > _CACHE_BYTES:
            _cache.popitem(last=False)
    return out
