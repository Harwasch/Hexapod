"""Video that outruns its data. On a real scan (2026-12-31) the data fell up to 28 s behind and
photos were stored with the pose and depth of a moment up to 12 s away."""

import json

import cv2
import numpy as np
import pytest
from test_pairing import PERIOD, full_range_y, notice, video_event

from buildup import worker
from buildup.worker import SETTLED_MS, UNNAMED, Camera, VideoPairing
from protocol import Packet
from sim.room import BASE, path, render
from vision.worker import KEY_MS, Browser, Vision


def views(n: int) -> list[tuple[int, tuple[float, ...], np.ndarray]]:
    out = []
    for i in range(n):
        pose = path(i * PERIOD / 1000 * 2)
        out.append((10_000 + i * PERIOD, pose, full_range_y(render(BASE, pose, 180)[0])))
    return out


def apart(a: tuple[float, ...], b: tuple[float, ...]) -> tuple[float, float]:
    """Between two poses: metres and degrees."""
    x, y = np.array(a), np.array(b)
    turn = 2 * np.arccos(min(1, abs(x[3:] @ y[3:]) / np.linalg.norm(x[3:]) / np.linalg.norm(y[3:])))
    return float(np.linalg.norm(x[:3] - y[:3])), float(np.degrees(turn))


@pytest.mark.parametrize("behind", [0, 1_000, 10_000, 28_000])
def test_photos_get_their_own_moment_however_late_the_data(behind: int, monkeypatch) -> None:
    """A good link that falls behind, as measured: the data's lag grows over the scan."""
    clock = [0]
    monkeypatch.setattr(worker, "ms", lambda: clock[0])
    camera, track = Camera(scanning=True), VideoPairing("phone")
    frames = views(420)
    poses = {stamp: pose for stamp, pose, _ in frames}
    came = [(i * PERIOD + behind * i / len(frames), i) for i in range(len(frames))]
    named: list[tuple[int, int]] = []  # stamp given, true stamp
    truth: dict[int, int] = {}
    for step in range(len(frames) + behind // PERIOD + 10):
        clock[0] = 1_000_000 + step * PERIOD
        while came and came[0][0] <= step * PERIOD:
            i = came.pop(0)[1]
            stamp, pose, y = frames[i]
            camera.update("pose", Packet("pose", stamp, pose).encode())
            if i % 9 != 5:  # some notices are lost
                camera.update("frame", notice(stamp, y, 90))
                named += [(s, truth[item.received]) for s, item in camera.named()]
        if step < len(frames) and camera.printing:
            stamp, _, y = frames[step]
            event = video_event(np.rot90(y, -1).copy(), clock[0] * 1000)
            given, planes = track.resolve(camera, event)
            if track.guessed:
                truth[clock[0]] = stamp
                assert planes is not None
                camera.hold(planes, False)
            else:
                named.append((given, stamp))
    off = np.array([apart(poses[a], poses[b]) for a, b in named])
    # This phone looks at one spot and swings back over the same views. A frame may take the
    # moment of an earlier look that is the same but for a few cm, never of another view.
    assert (off[:, 0] < 0.10).all() and (off[:, 1] < 2).all()
    assert (off[:, 0] < 0.05).mean() > 0.95
    # Every part of the scan has photos, the last seconds too.
    taken = sorted(t for _, t in named)
    assert len(taken) >= 60 and np.diff(taken).max() < 2_000
    assert frames[-1][0] - taken[-1] < 2_000


def test_held_frames_are_found_when_the_data_was_there_first(monkeypatch) -> None:
    """Data 10 s behind video that began with a good link: every held frame is used."""
    clock = [0]
    monkeypatch.setattr(worker, "ms", lambda: clock[0])
    camera = Camera(scanning=True)
    frames = views(150)
    held = {}
    for i, (stamp, _, y) in enumerate(frames):
        clock[0] = 1_000_000 + i * PERIOD
        turned = np.rot90(y, -1).copy()
        chroma = np.full((turned.shape[0] // 2, turned.shape[1] // 2), 128, np.uint8)
        count = len(camera.unnamed)
        camera.hold((turned, chroma, chroma), False)
        if len(camera.unnamed) > count:
            held[clock[0]] = stamp
    pairs = []
    for stamp, pose, y in frames:
        camera.update("pose", Packet("pose", stamp, pose).encode())
        camera.update("frame", notice(stamp, y, 90))
        pairs += [(s, held[item.received]) for s, item in camera.named()]
    assert all(abs(a - b) <= PERIOD for a, b in pairs)
    last = frames[-1][0] - SETTLED_MS
    assert len(pairs) >= 0.8 * sum(s <= last for s in held.values())
    assert camera.found == len(pairs)


def test_held_frames_stay_bounded_and_are_counted(monkeypatch) -> None:
    clock = [0]
    monkeypatch.setattr(worker, "ms", lambda: clock[0])
    camera = Camera(scanning=True)
    y, c = np.zeros((1280, 720), np.uint8), np.zeros((640, 360), np.uint8)
    for i in range(UNNAMED + 5):
        clock[0] = i * 1000
        camera.hold((y, c, c), False)
    assert len(camera.unnamed) == UNNAMED and camera.lost == 5
    assert camera.unnamed[0].planes[0].shape == (640, 360)
    camera.update("budget", b'{"level": "Watch"}')
    camera.update("budget", b'{"level": "Scan"}')
    assert not camera.unnamed


def test_a_guessed_frame_is_marked(capsys) -> None:
    frames = views(3)
    camera, track = Camera(scanning=True), VideoPairing("phone")
    for stamp, pose, y in frames[:2]:
        camera.update("pose", Packet("pose", stamp, pose).encode())
        camera.update("frame", notice(stamp, y, 90))
    y = np.rot90(frames[0][2], -1).copy()
    assert track.resolve(camera, video_event(y, 100_000))[0] == frames[0][0]
    assert not track.guessed
    track.resolve(camera, video_event(cv2.bitwise_not(y), 200_000))
    assert track.guessed


@pytest.mark.parametrize("depth_first", [True, False])
def test_a_found_frame_gets_the_depth_of_its_own_moment(depth_first: bool, monkeypatch) -> None:
    clock = [1_000_000]
    monkeypatch.setattr(worker, "ms", lambda: clock[0])
    camera = Camera(scanning=True)
    frames = views(8)
    stamp, pose, y = frames[1]
    turned = np.rot90(y, -1).copy()
    chroma = np.full((turned.shape[0] // 2, turned.shape[1] // 2), 128, np.uint8)
    camera.hold((turned, chroma, chroma), False)
    done = []
    for at, where, luma in frames:
        clock[0] += PERIOD
        mm = 1000 + (at - 10_000) // PERIOD
        depth = Packet("depth", at, width=8, height=6, indices=(mm,) * 48)
        camera.update("pose", Packet("pose", at, where).encode())
        if depth_first:
            camera.update("depth", depth.encode())
        camera.update("frame", notice(at, luma, 90))
        done += [camera.place("phone", s, item) for s, item in camera.named()]
    if not depth_first:
        assert done == [None]
        late = Packet("depth", stamp, width=8, height=6, indices=(1001,) * 48)
        done = [camera.complete(late)]
    (frame,) = done
    assert frame is not None and frame.ms == stamp and (frame.depth == 1001).all()
    assert np.allclose(frame.pose[:3], pose[:3])
    # Turned back to the sensor's own orientation, as its depth is.
    assert frame.rgb.shape[1] > frame.rgb.shape[0]


def test_a_still_phone_does_not_search_the_poses_for_every_notice(monkeypatch) -> None:
    """Every notice ties when nothing moves. One search each, 30 times a second, is too much."""
    camera = Camera(scanning=True)
    [(_, pose, y)] = views(1)
    for i in range(worker.NOTICES):
        stamp = 10_000 + i * PERIOD
        camera.update("pose", Packet("pose", stamp, pose).encode())
        near = np.clip(y.astype(int) + i % 2, 0, 255).astype(np.uint8)
        camera.update("frame", notice(stamp, near, 90))
    searched = []
    monkeypatch.setattr(camera, "pose_at", lambda stamp: searched.append(stamp))
    assert camera.pair(np.rot90(y, -1).copy(), pending=False) is not None
    assert not searched


@pytest.mark.parametrize("behind", [60, 300, 1_000])
async def test_a_slow_browser_scan_is_estimated_all_along(behind: int, monkeypatch) -> None:
    """A slow pan ties each frame with its neighbours, and nobody measures a browser's pose.
    Dropping ties left a visitor's whole scan without 3D (2026-12-31, the release check)."""
    grain = np.random.default_rng(3).integers(40, 215, (18, 32), np.uint8)
    wall = cv2.resize(grain, (1600, 900), interpolation=cv2.INTER_CUBIC)
    browser = Browser()

    def view(ms: int) -> np.ndarray:
        x, y = 400 + 120 * np.sin(ms / 5_000), 200 + 80 * np.sin(ms / 9_000)
        spot = np.array([[1, 0, x], [0, 1, y]], np.float32)
        flags = cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP
        return cv2.warpAffine(wall, spot, (640, 360), flags=flags)

    class Stream:
        def __init__(self, *_: object, **__: object) -> None: ...

        async def __aiter__(self):
            for at in range(0, 35_000, PERIOD):
                if (sent := (at - behind) // PERIOD * PERIOD) >= 0:
                    data = json.loads(notice(10_000 + sent, view(sent), 0))
                    browser.camera.update(
                        "frame", json.dumps(data | {"color": "bt709-full"}).encode()
                    )
                yield video_event(view(at), 1 + at * 1000)

        async def aclose(self) -> None: ...

    monkeypatch.setattr("vision.worker.rtc.VideoStream", Stream)
    browser.camera.update("budget", b'{"level": "Scan"}')
    vision, stamps = Vision(None, None), []  # type: ignore[arg-type]
    monkeypatch.setattr(vision, "work", lambda _, b: stamps.append(b.pending[-1].ms))
    await vision.video(None, "browser", browser)  # type: ignore[arg-type]
    assert np.diff([10_000, *stamps, 45_000 - behind]).max() < 3 * KEY_MS
    assert (np.diff(stamps) > 0).all()
