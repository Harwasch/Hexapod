"""Decoded phone video pairs with its own notice, depth and pose, or is dropped.

Office (2026-12-23): with no per-frame video timestamp the worker paired each
decoded frame with the latest notice. Searching each keyframe's image against
its depth puts the best fit a median 14 px (p90 34, max 45) away at 640 px;
the phone's own startup views, paired on the phone, sit at 0-4 px.
"""

import base64
import json

import cv2
import numpy as np

from buildup.pairing import MATCH, best, decode_print, luma_print
from buildup.worker import DEPTH_MS, Camera
from protocol import Packet
from sim.lidar import LENS
from sim.room import BASE, path, render

PERIOD = 67  # ms between published frames at 15 fps


def full_range_y(rgb: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2YCrCb)[..., 0]


def through_codec(y: np.ndarray) -> np.ndarray:
    """A lossy stand-in for VP8 at preview bitrates (it blurs and blocks)."""
    _, jpg = cv2.imencode(".jpg", y, [cv2.IMWRITE_JPEG_QUALITY, 30])
    out = cv2.imdecode(jpg, cv2.IMREAD_GRAYSCALE)
    assert out is not None
    return np.asarray(out, np.uint8)


def notice(stamp: int, y: np.ndarray, rotation: int = 90) -> bytes:
    body = {"ms": stamp, "k": LENS.tolist(), "rotation": rotation}
    body["print"] = base64.b64encode(luma_print(y).tobytes()).decode()
    return json.dumps(body).encode()


def scan(n: int, speed: float = 4) -> tuple[Camera, list[tuple[int, np.ndarray]]]:
    """A handheld-speed sim scan: notices and poses first, video turned 90 by WebRTC."""
    camera = Camera()
    camera.scanning = True
    video = []
    for i in range(n):
        stamp = 10_000 + i * PERIOD
        pose = path(i * PERIOD / 1000 * speed)
        rgb, _ = render(BASE, pose, 360)
        y = full_range_y(rgb)
        camera.update("pose", Packet("pose", stamp, pose).encode())
        camera.update("frame", notice(stamp, y))
        video.append((stamp, np.ascontiguousarray(np.rot90(through_codec(y), -1))))
    return camera, video


def test_print_matches_livelink_byte_for_byte() -> None:
    # Same plane and expectations as LiveLink's lumaPrintAveragesCellsRowByRow.
    y, x = np.indices((36, 64))
    plane = ((x * 3 + y * 5) % 256).astype(np.uint8)
    p = luma_print(plane)
    assert p.shape == (18, 32) and p[0, 0] == 4
    last = [(xx * 3 + yy * 5) % 256 for xx in (62, 63) for yy in (34, 35)]
    assert p[17, 31] == (sum(last) + 2) // 4
    assert decode_print(base64.b64encode(p.tobytes()).decode()) is not None
    assert decode_print(base64.b64encode(b"short").decode()) is None
    assert decode_print(None) is None


def test_late_video_pairs_with_its_own_notice_not_the_latest() -> None:
    camera, video = scan(24)
    latest = camera.last_frame
    # Video lags its notice by 100-300 ms; the latest notice is frames ahead.
    for stamp, y in video[-8:-2]:
        assert latest != stamp
        assert camera.pair(y, pending=False) == stamp


def test_a_frame_whose_notice_was_lost_is_dropped() -> None:
    camera, video = scan(12)
    stamp, y = video[6]
    camera.notices = type(camera.notices)(
        (n for n in camera.notices if n[0] != stamp), maxlen=camera.notices.maxlen
    )
    assert camera.pair(y, pending=False) is None


def test_ties_drop_unless_the_poses_agree() -> None:
    assert best([(1, 0.2), (2, 1.5)]) == 1
    assert best([(1, MATCH + 0.1)]) is None
    # Two captures 67 ms apart that look the same: only fine if they did not move.
    assert best([(1000, 0.2), (1067, 0.4)]) is None
    assert best([(1000, 0.2), (1067, 0.4)], same=lambda a, b: True) == 1000
    # Within one frame either way is the same capture to within a frame.
    assert best([(1000, 0.2), (1030, 0.3)]) == 1000


def test_paired_frames_take_depth_from_the_same_capture() -> None:
    camera, video = scan(4)
    stamp = video[1][0]
    camera.update(
        "depth", Packet("depth", stamp + DEPTH_MS + 1, width=1, height=1, indices=(900,)).encode()
    )
    assert camera.match(stamp) is None
    camera.update("depth", Packet("depth", stamp, width=1, height=1, indices=(900,)).encode())
    match = camera.match(stamp)
    assert match is not None and match[0] == stamp
