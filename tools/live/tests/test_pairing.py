"""Pair phone video by print, with a counted timing fallback and strict geometry gates.

Office (2026-12-23): with no per-frame video timestamp the worker paired each
decoded frame with the latest notice. Searching each keyframe's image against
its depth puts the best fit a median 14 px (p90 34, max 45) away at 640 px;
the phone's own startup views, paired on the phone, sit at 0-4 px.
"""

import asyncio
import base64
import json
from fractions import Fraction

import av
import cv2
import numpy as np
from livekit import rtc

from buildup.pairing import MATCH, best, decode_print, luma_print
from buildup.worker import DEPTH_MS, NOTICES, Camera, VideoPairing, yuv_planes
from protocol import Packet
from sim.lidar import LENS
from sim.room import BASE, path, render

PERIOD = 67  # ms between published frames at 15 fps


def full_range_y(rgb: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2YCrCb)[..., 0]


def notice(stamp: int, y: np.ndarray, rotation: int = 90) -> bytes:
    body = {"ms": stamp, "k": LENS.tolist(), "rotation": rotation}
    body["print"] = base64.b64encode(luma_print(y).tobytes()).decode()
    return json.dumps(body).encode()


def vp8_layer(images: list[np.ndarray], height: int, kbps: int) -> list[np.ndarray]:
    """Start a VP8 stream at a layer boundary, preserving full-range Y codes."""
    width = height * 16 // 9
    encoder = av.CodecContext.create("libvpx", "w")
    decoder = av.CodecContext.create("vp8", "r")
    encoder.width, encoder.height = width, height
    encoder.time_base = Fraction(1, 15)
    encoder.pix_fmt = "yuv420p"
    encoder.bit_rate = kbps * 1000
    encoder.thread_count = decoder.thread_count = 1
    encoder.options = {"deadline": "realtime", "lag-in-frames": "0"}
    planes = []
    for i, rgb in enumerate(images):
        scaled = cv2.resize(rgb, (width, height), interpolation=cv2.INTER_AREA)
        y, cr, cb = cv2.split(cv2.cvtColor(scaled, cv2.COLOR_RGB2YCrCb))
        chroma = [
            cv2.resize(c, (width // 2, height // 2), interpolation=cv2.INTER_AREA) for c in (cb, cr)
        ]
        i420 = np.vstack((y, np.vstack(chroma).reshape(height // 2, width)), dtype=np.uint8)
        frame = av.VideoFrame.from_ndarray(i420, format="yuv420p")
        frame.pts = i
        (packet,) = encoder.encode(frame)
        (decoded,) = decoder.decode(packet)
        raw = decoded.to_ndarray(format="yuv420p")
        uv = raw[height:].reshape(2, height // 2, width // 2)
        data = b"".join(np.rot90(p, -1).tobytes() for p in (raw[:height], *uv))
        received = rtc.VideoFrame(height, width, rtc.VideoBufferType.I420, data)
        planes.append(yuv_planes(received)[0])
    return planes


def source(n: int, speed: float, height: int) -> tuple[Camera, list[np.ndarray]]:
    camera = Camera(scanning=True)
    images = []
    for i in range(n):
        stamp = 10_000 + i * PERIOD
        pose = path(i * PERIOD / 1000 * speed)
        rgb, _ = render(BASE, pose, height)
        camera.update("pose", Packet("pose", stamp, pose).encode())
        camera.update("frame", notice(stamp, full_range_y(rgb)))
        images.append(rgb)
    return camera, images


def scan(n: int, speed: float = 4) -> tuple[Camera, list[tuple[int, np.ndarray]]]:
    """A handheld-speed sim scan: notices and poses first, video turned 90 by WebRTC."""
    camera, images = source(n, speed, 360)
    video = vp8_layer(images, 360, 900)
    return camera, [(n[0], y) for n, y in zip(camera.notices, video, strict=True)]


def degraded(rgb: np.ndarray) -> np.ndarray:
    y = cv2.GaussianBlur(full_range_y(rgb), (9, 9), 2)
    small = cv2.resize(y, (320, 180), interpolation=cv2.INTER_AREA)
    quantized = (small // 4) * 4 + 2
    ok, jpeg = cv2.imencode(".jpg", quantized, [cv2.IMWRITE_JPEG_QUALITY, 35])
    assert ok
    decoded = cv2.imdecode(jpeg, cv2.IMREAD_GRAYSCALE)
    assert decoded is not None
    return np.rot90(decoded, -1)


def test_adaptive_vp8_and_degraded_frames_match_the_original_notice() -> None:
    camera, images = source(20, speed=1, height=720)
    # Keep the same notice history across resolution switches in both directions
    # and a bitrate-only switch. The real phone currently disables simulcast.
    layers = [(720, 900), (360, 150), (360, 60), (180, 60), (720, 900)]
    received = []
    for i, (height, kbps) in enumerate(layers):
        received.extend(vp8_layer(images[i * 4 : i * 4 + 4], height, kbps))
    for video in (received, [degraded(image) for image in images]):
        for (stamp, _, _, expected), y in zip(camera.notices, video, strict=True):
            assert expected is not None
            score = np.abs(luma_print(np.rot90(y)).astype(float) - expected).mean()
            assert score <= MATCH
            assert camera.pair(y, pending=False) == stamp


def test_print_matches_livelink_byte_for_byte() -> None:
    # Swift uses integer cell edges and rounds halves up. Include the padded
    # test vector from PreviewTests.swift and non-divisible 4:3 preview rows.
    for h, w in [(36, 64), (480, 640)]:
        y, x = np.indices((h, w + 8))
        plane = ((x * 3 + y * 5) % 256).astype(np.uint8)[:, :w]
        expected = []
        for row in range(18):
            for col in range(32):
                cell = plane[
                    row * h // 18 : (row + 1) * h // 18, col * w // 32 : (col + 1) * w // 32
                ]
                expected.append((int(cell.sum()) + cell.size // 2) // cell.size)
        p = luma_print(plane)
        assert p.shape == (18, 32) and p.tobytes() == bytes(expected)
        decoded = decode_print(base64.b64encode(bytes(expected)).decode())
        assert decoded is not None and np.array_equal(decoded, p)
    assert decode_print(base64.b64encode(b"short").decode()) is None
    assert decode_print(None) is None


def test_late_video_pairs_with_its_own_notice_not_the_latest() -> None:
    camera, video = scan(24)
    latest = camera.last_frame
    # Video lags its notice by 100-300 ms; the latest notice is frames ahead.
    for stamp, y in video[-8:-2]:
        assert latest != stamp
        assert camera.pair(y, pending=False) == stamp


def test_lost_notice_has_no_print_match_when_neighbours_are_distinct() -> None:
    camera, video = scan(12)
    stamp, y = video[6]
    camera.notices = type(camera.notices)(
        (n for n in camera.notices if n[0] != stamp), maxlen=camera.notices.maxlen
    )
    assert camera.pair(y, pending=False) is None


def test_ties_drop_unless_the_poses_agree() -> None:
    assert best([(1, 0.2), (2, 1.5)]) == 1
    assert best([(1, MATCH)]) == 1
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


def test_print_tracks_raw_luma_for_applied_and_pending_rotations() -> None:
    # Exercise both 420f and 420v codes, including highlights and shadows.
    for black, white in [(0, 255), (16, 235)]:
        y = np.full((480, 640), black, np.uint8)
        y[20:320, 70:240] = white
        for turn in (0, 90, 180, 270):
            camera = Camera()
            camera.update("frame", notice(1000, y, rotation=turn))
            for pending in (False, True):
                plane = y if pending else np.rot90(y, -(turn // 90))
                h, w = plane.shape
                data = plane.tobytes() + bytes([128]) * (w * h // 2)
                frame = rtc.VideoFrame(w, h, rtc.VideoBufferType.I420, data)
                received = yuv_planes(frame)[0]
                assert np.array_equal(received, plane)
                assert camera.pair(received, pending=pending) == 1000


def test_contradicted_turn_uses_each_notices_gravity() -> None:
    # Both notices say landscape but the decoded plane is portrait. Opposite
    # poses resolve to opposite sensor turns even with the same announced turn.
    camera = Camera()
    y = np.arange(64 * 36, dtype=np.uint8).reshape(36, 64)
    for stamp, sign in [(1000, -1), (1067, 1)]:
        pose = (0, 0, 0, 0, 0, sign * 0.707107, 0.707107)
        camera.update("pose", Packet("pose", stamp, pose).encode())
        camera.update("frame", notice(stamp, y, rotation=0))
    assert camera.pair(np.rot90(y, 1), pending=False) == 1067


def test_undersized_plane_drops_one_frame_without_ending_the_track() -> None:
    camera, video = scan(1)
    stamp, y = video[0]
    assert camera.pair(y[:16, :16], pending=False) is None
    assert camera.pair(y, pending=False) == stamp


def test_static_video_uses_recent_sensor_time_even_with_missing_poses() -> None:
    camera, video = scan(24, speed=0)
    stamp, y = video[-1]
    assert camera.pair(y, pending=False) == stamp
    # Pose loss on an old notice must not veto every frame for the next 1.6 s.
    camera.poses.popleft()
    assert camera.pair(y, pending=False) == stamp
    # With a previous video-to-sensor time anchor prefer the nearby capture.
    assert camera.pair(y, pending=False, near=video[-4][0] + 9) == video[-4][0]


def test_time_breaks_only_indistinguishable_ties() -> None:
    assert best([(1067, 0.2), (1000, 0.2), (1134, 0.2)]) == 1134
    assert best([(1000, 0.2), (1067, 0.2), (1134, 2)]) is None
    assert best([(1000, MATCH + 1), (1067, MATCH + 1)]) is None


def test_malformed_print_cannot_enable_legacy_pairing_or_replace_calibration() -> None:
    camera, _ = scan(1)
    stamp = camera.last_frame
    for value in ("!" * 768, "ü" * 768, "YWJj", 1, None):
        assert decode_print(value) is None
        data = json.dumps({"ms": stamp + 100, "k": (LENS * 0.9).tolist(), "print": value})
        camera.update("frame", data.encode())
        assert camera.last_frame == stamp
        assert camera.k is not None and np.array_equal(camera.k, LENS)
        first = Camera()
        first.update("frame", data.encode())
        assert first.k is None


def test_notice_history_is_bounded_without_forgetting_print_capability() -> None:
    camera, _ = scan(1)
    for i in range(NOTICES + 9):
        camera.update("frame", json.dumps({"ms": 11000 + i, "k": LENS.tolist()}).encode())
    assert len(camera.notices) <= NOTICES
    assert camera.printing


def test_legacy_phone_keeps_latest_notice_and_depth_relative_pose() -> None:
    camera = Camera(scanning=True)
    for stamp in (1000, 1067):
        camera.update("frame", json.dumps({"ms": stamp, "k": LENS.tolist()}).encode())
    camera.update("pose", Packet("pose", 1000, path(0)).encode())
    camera.update("depth", Packet("depth", 1000, width=1, height=1, indices=(900,)).encode())
    assert not camera.printing
    match = camera.match(0)
    assert match is not None and match[0] == 1067
    assert camera.match(1067) is None


async def test_video_can_arrive_before_its_reliable_depth() -> None:
    camera, video = scan(2)
    first, stamp = (v[0] for v in video)
    camera.update("depth", Packet("depth", first, width=1, height=1, indices=(900,)).encode())
    assert camera.match(stamp) is None
    # The publisher sends reliable depth after the lossy frame notice.
    asyncio.get_running_loop().call_soon(
        camera.update, "depth", Packet("depth", stamp, width=1, height=1, indices=(901,)).encode()
    )
    match = await camera.match_video(stamp)
    assert match is not None and match[0] == stamp and match[2].item() == 901


def test_known_timestamp_windows_are_relative_to_video() -> None:
    camera = Camera(scanning=True)
    stamp = 1000
    camera.update("frame", notice(stamp, np.zeros((18, 32), np.uint8)))
    camera.update("depth", Packet("depth", stamp + 20, width=1, height=1, indices=(900,)).encode())
    camera.update("pose", Packet("pose", stamp + 61, path(0)).encode())
    assert camera.match(stamp) is None
    camera.update("pose", Packet("pose", stamp - 60, path(1)).encode())
    match = camera.match(stamp)
    assert match is not None and np.allclose(match[1], path(1))


def video_event(y: np.ndarray, timestamp_us: int) -> rtc.VideoFrameEvent:
    h, w = y.shape
    frame = rtc.VideoFrame(
        w, h, rtc.VideoBufferType.I420, y.tobytes() + bytes([128]) * (w * h // 2)
    )
    # LiveKit types the rotation field as the enum wrapper instead of its value.
    rotation = rtc.VideoRotation.VIDEO_ROTATION_0
    return rtc.VideoFrameEvent(frame, timestamp_us, rotation)  # type: ignore[arg-type]


async def test_high_score_uses_arrival_but_never_relaxes_geometry_windows(capsys) -> None:
    camera, video = scan(3)
    track = VideoPairing("phone")
    last, y = video[-1]
    rejected = np.zeros_like(y)
    assert camera.pair(rejected, False) is None
    stamp, planes = track.resolve(camera, video_event(rejected, 100_000))
    assert stamp == last and planes is not None and np.array_equal(planes[0], rejected)
    event = json.loads(capsys.readouterr().out)
    assert event["event"] == "video_pairing" and event["attempts"] == 1
    assert event["fallbacks"] == event["arrival"] == 1
    camera.update("depth", Packet("depth", last + 21, width=1, height=1, indices=(900,)).encode())
    assert await camera.match_video(stamp) is None
    camera.update("depth", Packet("depth", last, width=1, height=1, indices=(901,)).encode())
    camera.poses.clear()
    camera.update("pose", Packet("pose", last + 61, path(0)).encode())
    assert await camera.match_video(stamp) is None
    camera.update("pose", Packet("pose", last, path(0)).encode())
    assert await camera.match_video(stamp) is not None


def test_ambiguous_print_uses_relative_time_without_retraining_the_clock(capsys) -> None:
    camera = Camera(scanning=True)
    track = VideoPairing("phone")
    # A distinct anchor, then two similar views from different poses.
    for i, level in enumerate([40, 100, 101, 180]):
        stamp = 10_000 + i * PERIOD
        camera.update("frame", notice(stamp, np.full((36, 64), level, np.uint8), rotation=0))
        camera.update("pose", Packet("pose", stamp, path(i)).encode())
    start = 1_000_000
    anchor = np.full((36, 64), 40, np.uint8)
    assert track.resolve(camera, video_event(anchor, start))[0] == 10_000
    between = np.full_like(anchor, 100)
    between[:18] = 101
    assert camera.pair(between, False) is None
    assert track.resolve(camera, video_event(between, start + 90_000))[0] == 10_067
    event = json.loads(capsys.readouterr().out)
    assert event["attempts"] == 2 and event["fallbacks"] == 1 and event["arrival"] == 0
    # The first fallback was delayed 23 ms. Carrying that error forward
    # would pick 10067 again, instead of 10134.
    assert track.resolve(camera, video_event(between, start + 115_000))[0] == 10_134
    # Reset or discontinuous receive clocks must not select a stale notice.
    for timestamp in (0, start - 1, start + 10_000_000):
        track.resolve(camera, video_event(anchor, start))
        assert track.resolve(camera, video_event(between, timestamp))[0] == camera.last_frame
    track.report()
    event = json.loads(capsys.readouterr().out)
    assert event["attempts"] == 9 and event["fallbacks"] == 5 and event["arrival"] == 3


def test_real_metadata_and_legacy_phones_do_not_count_as_print_fallbacks(capsys) -> None:
    track = VideoPairing("phone")
    camera, video = scan(2)
    event = video_event(video[0][1], 1_000_000)
    event.metadata = rtc.FrameMetadata(user_timestamp=1234)
    assert track.resolve(camera, event) == (1234, None)
    event.metadata = None
    legacy = Camera()
    legacy.update("frame", json.dumps({"ms": 1000, "k": LENS.tolist()}).encode())
    assert track.resolve(legacy, event) == (0, None)
    track.report()
    assert not capsys.readouterr().out


def test_pairing_counters_are_bounded_and_include_recoveries(capsys) -> None:
    camera, video = scan(1)
    track = VideoPairing("phone")
    stamp, y = video[0]
    good = video_event(y, 100_000)
    bad = video_event(np.zeros_like(y), 0)
    for i in range(60):
        assert track.resolve(camera, bad if i < 30 else good)[0] == stamp
    track.report()
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [(e["attempts"], e["fallbacks"]) for e in events] == [(1, 1), (60, 30)]


def test_slow_low_bitrate_scan_keeps_frames_through_ambiguous_prints(capsys) -> None:
    camera, images = source(20, speed=0.25, height=720)
    track = VideoPairing("phone")
    start = 1_000_000
    # The first distinct frame establishes the offset. At slow speed a
    # neighbouring print can lie inside the ambiguity margin after compression.
    first = np.rot90(full_range_y(images[0]), -1)
    assert track.resolve(camera, video_event(first, start))[0] == 10_000
    video = vp8_layer(images[1:], 360, 60)
    for i, y in enumerate(video, 1):
        event = video_event(y, start + i * PERIOD * 1000)
        assert track.resolve(camera, event)[0] == 10_000 + i * PERIOD
    track.report()
    counters = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert counters["attempts"] == 20 and counters["arrival"] == 0
    assert counters["fallbacks"] > 0


def test_a_lost_pose_is_interpolated_from_its_neighbours() -> None:
    """30 Hz poses on the lossy lane: the frame's own pose packet never arrived."""
    from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

    def turning(ms: int) -> tuple[float, ...]:
        # 90 degrees/s about up, walking 0.5 m/s: a brisk hand-held sweep.
        q = Rotation.from_euler("y", 90 * ms / 1000, degrees=True).as_quat()
        return (0.5 * ms / 1000, 1.5, 0.0, *q.tolist())

    camera = Camera(scanning=True)
    stamp = 1033
    camera.update("frame", json.dumps({"ms": stamp, "k": LENS.tolist()}).encode())
    for ms in (967, 1000, 1067, 1100):  # 1033 was dropped
        camera.update("pose", Packet("pose", ms, turning(ms)).encode())
    camera.update("depth", Packet("depth", stamp, width=1, height=1, indices=(900,)).encode())
    match = camera.match(stamp)
    assert match is not None
    truth = np.array(turning(stamp))
    angle = (Rotation.from_quat(match[1][3:]).inv() * Rotation.from_quat(truth[3:])).magnitude()
    # The nearest neighbour was 33 ms away: 3 degrees and 1.6 cm off.
    assert np.degrees(angle) < 0.05
    assert np.linalg.norm(match[1][:3] - truth[:3]) < 0.001
    # A received pose is used exactly as sent.
    camera.selector = type(camera.selector)()
    camera.update("depth", Packet("depth", 1000, width=1, height=1, indices=(900,)).encode())
    exact = camera.match(1000)
    assert exact is not None and np.allclose(exact[1], turning(1000))
