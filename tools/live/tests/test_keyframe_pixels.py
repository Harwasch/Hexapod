"""Keyframe pixels stay in the camera's own orientation and colour range.

Office (2026-12-23): 42 of 45 keyframes were stored portrait 640x1138 against
landscape intrinsics, and blown out, because the worker kept LiveKit's turned,
video-range RGB.
"""

import json
import math

import cv2
import numpy as np
import pytest
from livekit import rtc

from buildup.geometry import SENSOR_MARK, Frame, inverted, to_sensor, upright
from buildup.worker import Camera, sensor_pixels
from sim.lidar import LENS

# ARKit camera-to-world, held portrait: the image's +X points down (PreviewRotation 90).
PORTRAIT = np.array([0, 0, 0, 0, 0, -math.sin(math.pi / 4), math.cos(math.pi / 4)])
UPSIDE_DOWN = np.array([0, 0, 0, 0, 0, 1.0, 0])


def scene() -> np.ndarray:
    """A landscape sensor image with no symmetry, so any turn or flip shows."""
    rgb = np.zeros((360, 640, 3), np.uint8)
    rgb[:120, :200] = (230, 40, 40)
    rgb[200:, 500:] = (40, 200, 60)
    rgb[150:170] = (250, 250, 250)
    return rgb


def i420(rgb: np.ndarray) -> rtc.VideoFrame:
    """Full-range planes, exactly what the phone's 420f buffers put on the wire."""
    ycrcb = cv2.cvtColor(rgb, cv2.COLOR_RGB2YCrCb)
    y = ycrcb[..., 0]
    cr = cv2.resize(
        ycrcb[..., 1], (rgb.shape[1] // 2, rgb.shape[0] // 2), interpolation=cv2.INTER_AREA
    )
    cb = cv2.resize(
        ycrcb[..., 2], (rgb.shape[1] // 2, rgb.shape[0] // 2), interpolation=cv2.INTER_AREA
    )
    data = bytearray(y.tobytes() + cb.tobytes() + cr.tobytes())
    return rtc.VideoFrame(rgb.shape[1], rgb.shape[0], rtc.VideoBufferType.I420, data)


def test_portrait_against_landscape_intrinsics_is_turned() -> None:
    assert inverted(640, 1138, LENS) and not inverted(640, 360, LENS)
    # A square camera cannot tell, so it never claims a turn.
    assert not inverted(640, 1138, np.array([1, 1, 0.5, 0.5]))
    assert upright(PORTRAIT, True) == 90
    assert upright(PORTRAIT * [1, 1, 1, 1, 1, -1, 1], True) == 270
    assert upright(UPSIDE_DOWN, False) == 180
    assert upright(np.array([0, 0, 0, 0, 0, 0, 1.0]), False) == 0


@pytest.mark.parametrize(("turn", "pose"), [(90, PORTRAIT), (270, None), (180, UPSIDE_DOWN)])
def test_turned_pixels_return_to_sensor_space(turn: int, pose: np.ndarray | None) -> None:
    sensor = scene()
    shown = np.rot90(sensor, -turn // 90)  # clockwise, as WebRTC applies it
    # Known rotation from the phone's frame notice, or the pose when it is absent.
    restored = (
        to_sensor(shown, LENS, PORTRAIT, turn) if pose is None else to_sensor(shown, LENS, pose)
    )
    assert np.array_equal(restored, sensor)
    # A notice that contradicts the image's shape is ignored.
    assert np.array_equal(to_sensor(sensor, LENS, PORTRAIT, 90), sensor)


def test_received_video_is_full_range_and_sensor_oriented() -> None:
    sensor = scene()
    rgb = sensor_pixels(i420(np.ascontiguousarray(np.rot90(sensor, -1))), LENS, PORTRAIT)
    assert rgb.shape == (360, 640, 3)
    # Within chroma subsampling of the original, away from colour edges.
    assert np.abs(rgb[60, 100].astype(int) - sensor[60, 100]).max() <= 4
    assert np.abs(rgb[280, 580].astype(int) - sensor[280, 580]).max() <= 4
    # Video-range decoding would clip this near-white stripe to 255.
    assert 245 <= rgb[160, 320].min() <= 252
    grey = np.full((360, 640, 3), 128, np.uint8)
    assert np.abs(sensor_pixels(i420(grey), LENS, PORTRAIT).astype(int) - 128).max() <= 1


def test_frame_notice_rotation_and_write_time_check() -> None:
    camera = Camera()
    camera.update("frame", json.dumps({"ms": 1, "k": LENS.tolist(), "rotation": 270}).encode())
    assert camera.rotation == 270
    camera.update("frame", json.dumps({"ms": 2, "k": LENS.tolist()}).encode())
    assert camera.rotation is None
    depth = np.full((60, 80), 2000, np.uint16)
    frame = Frame("phone", 1, PORTRAIT, LENS, depth, np.ascontiguousarray(np.rot90(scene(), -1)))
    with pytest.raises(ValueError, match="turned"):
        frame.patch()
    frame.rgb = scene()
    patch = frame.patch()
    jpeg = patch[24 + 2 * depth.size :]
    assert SENSOR_MARK in jpeg[:64]
    image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    assert image.shape == (360, 640, 3)


@pytest.mark.parametrize("turn", [0, 90, 180, 270])
def test_displayed_and_pending_rotations(turn: int) -> None:
    sensor = scene()
    angle = math.radians(-turn) / 2
    pose = np.array([0, 0, 0, 0, 0, math.sin(angle), math.cos(angle)])
    shown = np.rot90(sensor, -(turn // 90))
    for notice in (None, turn):
        assert np.array_equal(to_sensor(shown, LENS, pose, notice), sensor)
    # A later notice can arrive before the matching video frame. In particular
    # the shape cannot disambiguate opposite landscape or portrait rotations.
    camera = Camera()
    for stamp, degrees in [(100, turn), (150, (turn + 180) % 360)]:
        k = LENS if stamp == 100 else LENS * 0.9
        camera.update(
            "frame", json.dumps({"ms": stamp, "k": k.tolist(), "rotation": degrees}).encode()
        )
    lens, applied = camera.calibration(100, pending=False)
    assert np.array_equal(lens, LENS) and applied == turn
    if turn:
        # Nonzero SDK enums mean the display rotation is still pending.
        _, pending = camera.calibration(100, pending=True)
        assert pending == 0
        assert np.array_equal(to_sensor(sensor, LENS, pose, pending), sensor)


def test_explicit_rotation_wins_for_square_camera() -> None:
    sensor = scene()[:, :360]
    k = np.array([1, 1, 0.5, 0.5])
    assert np.array_equal(to_sensor(np.rot90(sensor, 1), k, PORTRAIT, 270), sensor)


def test_noninteger_notice_cannot_break_video_loop() -> None:
    camera = Camera()
    camera.update("frame", json.dumps({"ms": 1, "k": LENS.tolist(), "rotation": 90.0}).encode())
    assert camera.rotation is None
