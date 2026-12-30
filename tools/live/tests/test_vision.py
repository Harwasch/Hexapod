"""Browser camera track: windows in arbitrary model frames back to one metric, level track."""

import asyncio
import base64
import io
import json
from itertools import pairwise
from unittest.mock import AsyncMock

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
from vision.worker import OVERLAP, STEP, Key, Vision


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


class FakeParticipant:
    def __init__(self) -> None:
        self.sent: list[tuple[str, bytes, bool]] = []
        self.told: list[dict[str, object]] = []

    async def publish_data(
        self,
        data: bytes,
        *,
        topic: str,
        reliable: bool = True,
        destination_identities: list[str] | None = None,
    ) -> None:
        if topic == "vision":
            assert destination_identities == ["sensor:abc"]
            self.told.append(json.loads(data))
            return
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
    sent = room.local_participant.sent
    assert [t for t, _, _ in sent] == ["geometry.v1"] * 2 * STEP
    bodies = [json.loads(data) for _, data, _ in sent]
    assert all(b["sensorId"] == "abc" and b["estimated"] is True for b in bodies)
    packets = [Packet.decode(base64.b64decode(b["packet"])) for b in bodies]
    assert [p.kind for p in packets] == ["pose", "depth"] * STEP
    pose, depth_packet = packets[0], packets[1]
    assert pose.ms == 0 and np.allclose(pose.values[:3], 0, atol=1e-5)
    assert (depth_packet.width, depth_packet.height) == (80, 60)
    assert set(depth_packet.indices) == {1500}
    assert all(len(data) < 15 * 1024 for _, data, _ in sent)
    assert pose7(np.eye(4)) == [0, 0, 0, 0, 0, 0, 1]
    assert not room.local_participant.sent[0][2]  # pose is lossy, like the phone's
    # The person walking hears that it works, and when it no longer fits on.
    assert room.local_participant.told == [{"ready": True, "placed": STEP, "track": "good"}]
    strangers = [Key(k.ms + 5000, k.jpeg, k.portrait, k.up) for k in keys]
    asyncio.run(vision.window("abc", b, strangers))
    assert room.local_participant.told[-1] == {"ready": True, "placed": STEP, "track": "lost"}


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
            arrays["metric"] = np.full((len(seen), 96, 128), 1.5, np.float32)
        np.savez(data, **arrays)  # type: ignore[arg-type]
        return data.getvalue()

    out = asyncio.run(bench(tmp_path, remote, 100))
    assert out["keyframes"] == n
    assert out["ate_rmse_cm"] < 0.5  # type: ignore[operator]
    assert abs(out["scale_error_pct"]) < 0.5  # type: ignore[arg-type]


def test_diagnosis_splits_lens_network_and_unit_error(tmp_path) -> None:  # type: ignore[no-untyped-def]
    from vision.bench import diagnosis

    truth = walk(3)
    k = np.array([[50, 0, 32], [0, 50, 24], [0, 0, 1]], np.float32)
    raw = np.full((3, 48, 64), 300 * 2.0 / 40, np.float32)  # 2 m at a true focal of 40 px
    data = io.BytesIO()
    np.savez(
        data,
        depth=np.ones((3, 48, 64), np.float32),
        # Cameras half the true spacing (2 m per unit), depth saying 4 m per unit.
        extrinsics=np.array(model_frame(truth, Sim3(0.5, np.eye(3), np.zeros(3))), np.float32),
        intrinsics=np.stack([k, k, k]),
        metric=np.full((3, 48, 64), 4.0, np.float32),
        metric_raw=raw,
    )
    cv2.imwrite(str(tmp_path / "0.depth.png"), np.full((30, 40), 1600, np.uint16))
    truth_k = [40 / 64, 40 / 48, 0.5, 0.5]
    by_ms = dict(zip([0, 1, 2], truth, strict=True))
    focal, metric, units = diagnosis(data.getvalue(), [0, 1, 2], tmp_path, truth_k, by_ms)
    assert focal == pytest.approx(1.25)  # guessed 50 px for a 40 px lens
    assert metric == pytest.approx(2.0 / 1.6)  # the network says 2 m where LiDAR says 1.6
    assert units == pytest.approx(2.0)  # depth would make the track twice too big


def test_metric_scale_every_window_stops_scale_drift() -> None:
    """A long walk whose windows' cameras are a little noisy: chained through 10 cm
    overlaps the scale wanders; scaled by each window's metric depth it holds."""
    n = 80
    truth = []
    for i in range(n):
        m = np.eye(4)
        m[:3, :3] = rot("y", 2 * i)
        m[:3, 3] = [0.1 * i, 1.5, 0.02 * np.sin(i)]
        truth.append(m)
    stamps = [330 * i for i in range(n)]

    def run(pull: float) -> float:
        rng = np.random.default_rng(11)
        track, placed = Track(pull=pull), {}
        start = 0
        while start < n:
            idx = list(range(max(0, start - OVERLAP), min(n, start + STEP)))
            sim = Sim3(rng.uniform(0.5, 2), rot("y", rng.uniform(-180, 180)), rng.normal(size=3))
            cams = [gl_from_w2c(w) for w in model_frame([truth[i] for i in idx], sim)]
            for c in cams:
                c[:3, 3] += rng.normal(0, 0.01 * sim.scale, 3)  # 1 cm of camera noise
            metres = rng.normal(1, 0.05) / sim.scale  # a 5% metric guess
            out = track.add(
                [stamps[i] for i in idx],
                cams,
                [np.ones((4, 4))] * len(idx),
                up=up_in_camera(truth[idx[0]]),
                metres=metres,
            )
            placed.update({s: c for s, c, _ in out})
            start += STEP
        # Every stretch of the walk at its true length, not only the ends.
        got = np.array([placed[s][:3, 3] for s in stamps])
        want = np.array([t[:3, 3] for t in truth])
        spans = [(i, i + 10) for i in range(0, n - 10, 5)]
        return max(
            abs(np.linalg.norm(got[b] - got[a]) / np.linalg.norm(want[b] - want[a]) - 1)
            for a, b in spans
        )

    # Each window's own metric guess is 5% off, so a 10-camera span can be ~2 sigma off.
    assert run(1.0) < 0.1
    assert run(0.2) < run(0.0)


def test_windows_keep_their_overlap_while_the_gpu_is_busy() -> None:
    """Three seconds of GPU is about nine keyframes, more than one window holds."""
    from vision.worker import MAX_STRIDE, Browser

    room, sizes = FakeRoom(), []
    truth = walk(60)
    fail = {3}

    async def remote(jpegs: list[bytes], metric: bool) -> bytes:
        seen = [int(j) for j in jpegs]
        sizes.append(seen)
        if len(sizes) in fail:
            raise RuntimeError("lost")
        n = len(seen)
        data = io.BytesIO()
        depth = np.full((n, 48, 64), 1.5, np.float32)
        k = np.array([[50, 0, 32], [0, 50, 24], [0, 0, 1]], np.float32)
        w2c = np.array(model_frame([truth[i] for i in seen], Sim3()), np.float32)
        np.savez(
            data, depth=depth, extrinsics=w2c, intrinsics=np.repeat(k[None], n, 0), metric=depth
        )
        return data.getvalue()

    vision, b = Vision(room, remote), Browser()  # type: ignore[arg-type]

    async def run() -> None:
        for i in range(60):
            b.pending.append(Key(330 * i, str(i).encode(), False, None))
            if i % 9 == 0 and (keys := b.next_window()):
                await vision.window("abc", b, keys)

    asyncio.run(run())
    assert len(sizes) == 6 and all(len(s) == STEP + OVERLAP for s in sizes[1:])
    for before, after in pairwise(sizes):
        lost = sizes.index(before) + 1 in fail
        overlap = before[:OVERLAP] if lost else before[-OVERLAP:]
        assert after[:OVERLAP] == overlap
        assert max(b - a for a, b in pairwise(after[OVERLAP:])) <= MAX_STRIDE
    # One frame of reference throughout: the last camera is where the walk ended.
    last = sizes[-1][-1]
    want = truth[0][:3, :3].T @ (truth[last][:3, 3] - truth[sizes[0][0]][:3, 3])
    got = np.array(b.track.cameras[330 * last])[:3, 3]
    assert np.linalg.norm(got) == pytest.approx(np.linalg.norm(want), rel=0.02)


def test_a_cold_gpu_start_holds_the_walk_then_works_it_off_in_close_steps() -> None:
    """22 s of keyframes wait for the GPU. Its first windows must not spread over them."""
    from vision.worker import HOLD_MS, MAX_STRIDE, Browser

    calls: list[int] = []

    async def remote(jpegs: list[bytes], metric: bool) -> bytes:
        calls.append(len(jpegs))
        b.pending.extend(Key(330 * i, b"x", False, None) for i in range(1, 67))
        return b""

    vision, b = Vision(FakeRoom(), remote), Browser()  # type: ignore[arg-type]
    b.camera.scanning = True
    b.pending.append(Key(0, b"x", False, None))
    b.busy = True
    assert not vision.awake()
    asyncio.run(vision.start("abc", b))
    assert calls == [0] and vision.awake() and not b.busy
    newest = 330 * 66
    assert newest - b.pending[0].ms <= HOLD_MS
    seen: list[int] = []
    while keys := b.next_window():
        seen += [k.ms for k in keys]
        b.tail = keys[-OVERLAP:]
    placed = sorted(set(seen))
    assert max(np.diff(placed)) <= MAX_STRIDE * 330
    assert newest - placed[-1] < STEP * 330  # caught up


def test_a_scan_over_before_the_gpu_is_up_is_still_worked_off() -> None:
    from vision.worker import Browser

    windows: list[int] = []

    async def remote(jpegs: list[bytes], metric: bool) -> bytes:
        if not jpegs:
            b.camera.scanning = False  # Stop, while the GPU starts
        else:
            windows.append(len(jpegs))
        return b""

    vision, b = Vision(FakeRoom(), remote), Browser()  # type: ignore[arg-type]
    vision.place = AsyncMock()  # type: ignore[method-assign]

    async def run() -> None:
        b.camera.scanning = True
        b.pending.extend(Key(330 * i, b"x", False, None) for i in range(1, 40))
        vision.work("abc", b)
        for _ in range(50):
            await asyncio.sleep(0)
        # Nothing keeps going, and nothing wakes the GPU again, once it is worked off.
        vision.replied = None
        vision.work("abc", b)
        assert not b.busy

    asyncio.run(run())
    assert len(windows) >= 3 and len(b.pending) < STEP


def test_a_gpu_that_will_not_start_is_tried_again() -> None:
    from vision.worker import Browser

    async def remote(jpegs: list[bytes], metric: bool) -> bytes:
        raise RuntimeError("closed")

    vision, b = Vision(FakeRoom(), remote), Browser()  # type: ignore[arg-type]
    b.busy = True
    asyncio.run(vision.start("abc", b))
    assert not vision.awake() and not b.busy


def test_a_page_hears_when_the_gpu_is_up() -> None:
    """It is told no at once and yes after the start, and the GPU gets one call for both
    of the page's questions."""
    from vision.worker import Browser

    calls, said = [], []

    async def remote(jpegs: list[bytes], metric: bool) -> bytes:
        calls.append(len(jpegs))
        await asyncio.sleep(0.01)
        if len(calls) == 2:
            raise RuntimeError("closed")
        return b""

    class Room:
        @property
        def local_participant(self) -> "Room":
            return self

        async def publish_data(self, data: bytes, **to: object) -> None:
            said.append((json.loads(data)["ready"], to["topic"], to["destination_identities"]))

    async def run() -> None:
        vision, page = Vision(Room(), remote), Browser()  # type: ignore[arg-type]
        await asyncio.gather(vision.ready("a", page), vision.ready("a", page))
        assert calls == [0]
        assert [s[0] for s in said] == [False, False, True, True]
        assert said[0][1:] == ("vision", ["sensor:a"])
        said.clear()
        vision.replied = None  # asleep again, and the budget is spent
        await vision.ready("a", page)
        assert [s[0] for s in said] == [False, None]

    asyncio.run(run())


def test_a_forgotten_page_or_scan_stops_using_the_gpu(monkeypatch: pytest.MonkeyPatch) -> None:
    from vision import worker

    now, calls = [1000.0], []
    monkeypatch.setattr(worker.time, "monotonic", lambda: now[0])

    async def remote(jpegs: list[bytes], metric: bool) -> bytes:
        calls.append(now[0])
        return b""

    class Room:
        async def publish_data(self, data: bytes, **to: object) -> None:
            pass

    room = Room()
    room.local_participant = room  # type: ignore[attr-defined]
    vision, page = Vision(room, remote), worker.Browser()  # type: ignore[arg-type]

    async def left_open() -> None:
        for _ in range(3600 // 5):
            await vision.ready("a", page)
            now[0] += 5

    asyncio.run(left_open())
    assert calls and calls[-1] - calls[0] < worker.IDLE_S

    page.camera.scanning = True
    began = now[0]
    assert page.may_scan()
    now[0] = began + worker.SCAN_S + 1
    assert not page.may_scan()
    page.camera.scanning = False
    assert not page.may_scan()
    page.camera.scanning = True
    assert page.may_scan()  # a new scan starts its own count


def test_the_lens_settles_over_the_scan() -> None:
    """One camera has one focal length, so one window's bad guess does not resize it."""
    from vision.worker import Browser

    b, sizes = Browser(), []
    for guess in (50.0, 52.0, 90.0, 48.0):
        k = np.array([[guess, 0, 32], [0, guess, 24], [0, 0, 1]], np.float32)
        sizes.append(b.lens(np.stack([k] * STEP), 64, 48))
    assert sizes[2] == pytest.approx(52 / 64) and sizes[3] == pytest.approx(51 / 64)


@pytest.mark.parametrize("color", ["bt709-full", "bt601-video"])
def test_decoded_colour_follows_the_senders_encoding(color: str) -> None:
    from buildup.geometry import COLORS, decoded_rgb

    kr, kb, video = COLORS[color]
    for rgb in ([200, 40, 60], [30, 180, 90], [128, 128, 128], [255, 255, 255]):
        r, g, b = rgb
        y = kr * r + (1 - kr - kb) * g + kb * b
        cb, cr = (b - y) / (2 * (1 - kb)), (r - y) / (2 * (1 - kr))
        if video:
            y, cb, cr = 16 + y * 219 / 255, cb * 224 / 255, cr * 224 / 255
        planes = (np.full((4, 4), y), np.full((2, 2), cb + 128), np.full((2, 2), cr + 128))
        yuv = tuple(np.clip(p.round(), 0, 255).astype(np.uint8) for p in planes)
        assert np.abs(decoded_rgb(yuv, color)[1, 1].astype(int) - rgb).max() <= 3  # type: ignore[arg-type]


async def test_a_call_waits_while_other_scans_have_every_gpu() -> None:
    from buildup.budget import Budget, reserved

    states = ["busy", "busy", "gpu", "capped", "busy"]

    async def send(url: str, body: dict) -> dict:
        return {"state": states.pop(0)}

    budget = Budget("https://a/api/v1/scenes/s", send=send)
    await reserved(budget, pause=0)
    assert budget.reservation
    with pytest.raises(RuntimeError):  # spent for today: no use waiting
        await reserved(budget, pause=0)
    with pytest.raises(RuntimeError):  # and not forever
        await reserved(budget, wait=0, pause=0)
