"""Browser camera track: windows in arbitrary model frames back to one metric, level track."""

import asyncio
import io
import json

import cv2
import numpy as np
import pytest

from protocol import Packet
from vision.track import (
    CV_TO_GL,
    Sim3,
    Track,
    camera_up,
    depth_grid,
    gl_from_w2c,
    level,
    metric_scale,
    pose7,
    quaternion,
)
from vision.worker import OVERLAP, STEP, Key, Vision, still_message


def rot(axis: str, degrees: float) -> np.ndarray:
    a = np.radians(degrees)
    c, s = np.cos(a), np.sin(a)
    return {
        "x": np.array([[1, 0, 0], [0, c, -s], [0, s, c]]),
        "y": np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]]),
        "z": np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]]),
    }[axis]


def walk(n: int) -> list[np.ndarray]:
    """A person walking a 3 m arc at eye height, turning and tilting the phone."""
    out = []
    for i in range(n):
        t = i / max(1, n - 1)
        m = np.eye(4)
        m[:3, :3] = rot("y", 120 * t) @ rot("x", -10 - 8 * np.sin(6 * t)) @ rot("z", 3 * t)
        m[:3, 3] = [3 * np.sin(2 * t), 1.5 + 0.05 * np.sin(9 * t), 3 * (1 - np.cos(2 * t))]
        out.append(m)
    return out


def model_frame(c2w: list[np.ndarray], sim: Sim3) -> list[np.ndarray]:
    """The same cameras as a model would report them: its own frame, scale and axes."""
    w2c = []
    for m in c2w:
        moved = sim.apply(m) @ CV_TO_GL  # back to OpenCV axes
        w2c.append(np.linalg.inv(moved)[:3, :4])
    return w2c


def up_in_camera(c2w: np.ndarray) -> np.ndarray:
    return c2w[:3, :3].T @ np.array([0.0, 1.0, 0.0])


def test_quaternion_round_trip() -> None:
    from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

    for seed in range(50):
        r = Rotation.random(random_state=seed)
        q = quaternion(r.as_matrix())
        assert np.allclose(np.abs(q @ r.as_quat()), 1, atol=1e-9)


def test_gl_axes_flip_y_and_z() -> None:
    w2c = np.eye(4)[:3]
    c2w = gl_from_w2c(w2c)
    # An OpenCV camera looks down +Z with +Y down; the protocol's looks down -Z, +Y up.
    assert np.allclose(c2w[:3, :3] @ [0, 0, -1], [0, 0, 1])
    assert np.allclose(c2w[:3, :3] @ [0, 1, 0], [0, -1, 0])


def test_level_and_camera_up() -> None:
    for up in ([0, 0, 1], [1, 2, 3], [0, -1, 0.01], [0, -1, 0]):
        u = np.array(up, float) / np.linalg.norm(up)
        assert np.allclose(level(u) @ u, [0, 1, 0], atol=1e-6)
    # Upright portrait: gravity reads along +y. Turned 90 degrees to landscape-left, the
    # reading is along +x and the page's frame has turned with the screen.
    assert np.allclose(camera_up([0, 9.8, 0], 0), [0, 1, 0])
    assert np.allclose(camera_up([9.8, 0, 0], 90), [0, 1, 0], atol=1e-9)
    assert np.allclose(camera_up([-9.8, 0, 0], 270), [0, 1, 0], atol=1e-9)


def test_windows_rebuild_a_metric_level_walk() -> None:
    truth = walk(23)
    stamps = [1000 + 330 * i for i in range(len(truth))]
    depth = [np.full((48, 64), 2.0) for _ in truth]  # metres
    track, placed = Track(), {}
    start = 0
    rng = np.random.default_rng(3)
    while start < len(truth):
        idx = list(range(max(0, start - OVERLAP), min(len(truth), start + STEP)))
        # Every window: a fresh random model frame, scale and position.
        r = rot("x", rng.uniform(-90, 90)) @ rot("y", rng.uniform(-180, 180))
        sim = Sim3(rng.uniform(0.2, 5), r, rng.normal(size=3))
        cams = [gl_from_w2c(w) for w in model_frame([truth[i] for i in idx], sim)]
        model_depth = [depth[i] * sim.scale for i in idx]
        first = not track.cameras
        out = track.add(
            [stamps[i] for i in idx],
            cams,
            model_depth,
            up=up_in_camera(truth[idx[0]]) if first else None,
            metres=1 / sim.scale if first else None,
        )
        placed.update({s: (c, d) for s, c, d in out})
        start += STEP
    assert sorted(placed) == stamps
    got = [placed[s][0] for s in stamps]
    # Metric: distances between cameras match the walk.
    for a, b in [(0, 22), (3, 17), (5, 6)]:
        want = np.linalg.norm(truth[a][:3, 3] - truth[b][:3, 3])
        assert np.linalg.norm(got[a][:3, 3] - got[b][:3, 3]) == pytest.approx(want, rel=1e-6)
    # Level: every camera's up matches the truth (only yaw and position are free).
    for g, t in zip(got, truth, strict=True):
        assert np.allclose(up_in_camera(g), up_in_camera(t), atol=1e-6)
    # Depth came back in metres.
    assert all(np.allclose(placed[s][1], 2.0) for s in stamps)


def test_track_waits_for_scale_and_drops_a_window_with_no_overlap() -> None:
    track = Track()
    cams = [np.eye(4)] * 3
    assert track.add([1, 2, 3], cams, [np.ones((4, 4))] * 3) == []
    assert len(track.add([1, 2, 3], cams, [np.ones((4, 4))] * 3, metres=1.0)) == 3
    assert track.add([7, 8, 9], cams, [np.ones((4, 4))] * 3) == []


def test_metric_scale_and_grid() -> None:
    model = np.full((60, 80), 0.5)
    metric = np.full((60, 80), 2.0)
    metric[:5] = np.nan
    assert metric_scale(model, metric) == pytest.approx(4.0)
    assert metric_scale(model, np.zeros_like(model)) is None
    w, h, mm = depth_grid(np.full((480, 640), 1.2345), portrait=False)
    assert (w, h, mm.shape) == (80, 60, (60, 80)) and mm.dtype == np.uint16
    assert set(mm.ravel()) == {1234} or set(mm.ravel()) == {1235}
    w, h, _ = depth_grid(np.full((640, 480), 1.0), portrait=True)
    assert (w, h) == (60, 80)


def test_still_fits_the_packet_budget() -> None:
    noise = np.random.default_rng(0).integers(0, 255, (378, 504, 3), dtype=np.uint8)
    ok, frame = cv2.imencode(".jpg", noise, [cv2.IMWRITE_JPEG_QUALITY, 95])
    assert ok
    body = still_message(5, [0.8, 1.1, 0.5, 0.5], [0, 0, 0, 0, 0, 0, 1], frame.tobytes())
    assert body is None or len(body) < 15 * 1024
    smooth = np.zeros((378, 504, 3), np.uint8)
    smooth[:, :, 1] = np.linspace(0, 255, 504, dtype=np.uint8)
    ok, frame = cv2.imencode(".jpg", smooth)
    body = still_message(5, [0.8, 1.1, 0.5, 0.5], [0, 0, 0, 0, 0, 0, 1], frame.tobytes())
    assert body is not None and len(body) < 15 * 1024
    assert json.loads(body)["ms"] == 5


class FakeParticipant:
    def __init__(self) -> None:
        self.sent: list[tuple[str, bytes, bool]] = []

    async def publish_data(self, data: bytes, *, topic: str, reliable: bool = True) -> None:
        self.sent.append((topic, data, reliable))


class FakeRoom:
    def __init__(self) -> None:
        self.local_participant = FakeParticipant()


def test_a_window_goes_back_to_the_room_for_its_sensor() -> None:
    truth = walk(STEP)
    sim = Sim3(0.5, rot("y", 40), np.array([1.0, 2.0, 3.0]))
    w2c = model_frame(truth, sim)
    depth = np.full((STEP, 48, 64), 1.5 * sim.scale, np.float32)
    k = np.array([[50, 0, 32], [0, 50, 24], [0, 0, 1]], np.float32)
    data = io.BytesIO()
    np.savez(
        data,
        depth=depth,
        conf=np.ones_like(depth),
        extrinsics=np.array(w2c, np.float32),
        intrinsics=np.repeat(k[None], STEP, axis=0),
        metric=np.full((96, 128), 1.5, np.float32),
    )
    calls: list[bool] = []

    async def remote(jpegs: list[bytes], metric: bool) -> bytes:
        calls.append(metric)
        return data.getvalue()

    room = FakeRoom()
    vision = Vision(room, remote)  # type: ignore[arg-type]
    from vision.worker import Browser

    b = Browser()
    _, frame = cv2.imencode(".jpg", np.zeros((378, 504, 3), np.uint8))
    keys = [Key(100 * i, frame.tobytes(), False, up_in_camera(truth[0])) for i in range(STEP)]
    asyncio.run(vision.window("abc", b, keys))
    assert calls == [True]
    topics = [t for t, _, _ in room.local_participant.sent]
    assert topics == ["vision/abc/pose", "vision/abc/depth", "vision/abc/still"] * STEP
    pose = Packet.decode(room.local_participant.sent[0][1])
    assert pose.kind == "pose" and pose.ms == 0 and np.allclose(pose.values[:3], 0, atol=1e-5)
    depth_packet = Packet.decode(room.local_participant.sent[1][1])
    assert (depth_packet.width, depth_packet.height) == (80, 60)
    assert set(depth_packet.indices) == {1500}
    still = json.loads(room.local_participant.sent[2][1])
    assert still["k"] == pytest.approx([50 / 64, 50 / 48, 0.5, 0.5])
    assert pose7(np.eye(4)) == [0, 0, 0, 0, 0, 0, 1]
    assert not room.local_participant.sent[0][2]  # pose is lossy, like the phone's


def test_only_moving_cameras_without_their_own_pose_are_estimated() -> None:
    from vision.worker import Browser

    b = Browser()
    b.camera.update("budget", b'{"level":"Scan","pin":null,"simulated":false,"fixed":false}')
    assert b.estimating()
    b.fixed = True
    assert not b.estimating()
    b.fixed, b.own_pose = False, True
    assert not b.estimating()


def test_bench_scores_a_recorded_walk(tmp_path) -> None:  # type: ignore[no-untyped-def]
    from vision.bench import bench

    n = 30
    truth = walk(n)
    for i in range(n):
        # Each frame's index is its grey level, so the fake model knows which it sees.
        cv2.imwrite(str(tmp_path / f"{i * 340}.jpg"), np.full((360, 640, 3), i * 8, np.uint8))
    (tmp_path / "truth.json").write_text(
        json.dumps({str(i * 340): m.ravel().tolist() for i, m in enumerate(truth)})
    )
    sim = Sim3(0.4, rot("x", 25), np.array([2.0, -1.0, 0.5]))

    async def remote(jpegs: list[bytes], metric: bool) -> bytes:
        grey = [cv2.imdecode(np.frombuffer(j, np.uint8), cv2.IMREAD_GRAYSCALE) for j in jpegs]
        seen = [round(float(g.mean()) / 8) for g in grey if g is not None]
        depth = np.full((len(seen), 48, 64), 1.5 * sim.scale, np.float32)
        k = np.array([[50, 0, 32], [0, 50, 24], [0, 0, 1]], np.float32)
        data = io.BytesIO()
        arrays = {
            "depth": depth,
            "conf": np.ones_like(depth),
            "extrinsics": np.array(model_frame([truth[i] for i in seen], sim), np.float32),
            "intrinsics": np.repeat(k[None], len(seen), axis=0),
        }
        if metric:
            arrays["metric"] = np.full((96, 128), 1.5, np.float32)
        np.savez(data, **arrays)  # type: ignore[arg-type]
        return data.getvalue()

    out = asyncio.run(bench(tmp_path, remote, 100))
    assert out["keyframes"] == n
    assert out["ate_rmse_cm"] < 0.5  # type: ignore[operator]
    assert abs(out["scale_error_pct"]) < 0.5  # type: ignore[arg-type]
