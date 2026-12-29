"""The fused surface: what is sent, when, and what stays stored."""

import asyncio
import json
import struct
import zlib

import numpy as np
import pytest

from bench.room import K, room
from buildup.fusion import Fusion
from buildup.mesh import MeshArchive
from buildup.shape import BLOCKS, HEAD, Shapes, anchor, fine, unpacked
from buildup.worker import Camera
from protocol import Packet

TRIANGLE = (np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], np.float32), np.array([[0, 1, 2]]))
EMPTY = (np.zeros((0, 3), np.float32), np.zeros((0, 3), np.uint16))


class Volume:
    def __init__(self) -> None:
        self.frames: list[tuple] = []
        self.changes: dict = {}
        self.batches: list[bytes] = []

    def fill(self, data: bytes) -> None:
        self.batches.append(data)

    def integrate(self, pose, k, depth_mm, weight=1.0, sure=None) -> None:
        self.frames.append((pose, k, depth_mm, weight, sure))

    def dirty(self, limit):
        out = [(block, *self.changes.pop(block)) for block in list(self.changes)[:limit]]
        return out


def camera(scanning: bool = True) -> Camera:
    cam = Camera()
    cam.update("budget", json.dumps({"level": "Scan" if scanning else "Watch"}).encode())
    cam.k = np.array([1, 1, 0.5, 0.5])
    return cam


def pose(cam: Camera, stamp: int, x: float = 0) -> None:
    cam.update("pose", Packet("pose", stamp, (x, 0, 0, 0, 0, 0, 1)).encode())


def depth(stamp: int, estimated: bool = False) -> Packet:
    packet = Packet("depth", stamp, width=80, height=60, indices=(900,) * 4800)
    packet.estimated = estimated
    return packet


def shapes() -> tuple[Shapes, Volume, list[tuple[str, Packet]]]:
    volume = Volume()
    sent: list[tuple[str, Packet]] = []

    async def send(data: bytes) -> None:
        size = data[0]
        sent.append((data[1 : 1 + size].decode(), Packet.decode(data[1 + size :])))

    return Shapes(lambda: volume, MeshArchive(None), send), volume, sent


def test_a_block_keeps_its_name() -> None:
    names = {anchor((x, y, z)) for x in (-3, 0, 5) for y in (-2, 0, 9) for z in (-1, 0, 7)}
    assert len(names) == 27
    assert min(names) >= 1 << 21  # The web tells them from a phone's own batches by this.
    assert max(names) < 1 << 32
    with pytest.raises(ValueError):
        anchor((5000, 0, 0))


async def test_a_depth_waits_for_its_pose() -> None:
    s, volume, _ = shapes()
    cam = camera()
    s.depth("phone", cam, depth(1000))
    await s.step("phone", cam)
    assert not volume.frames
    pose(cam, 1000, 2)
    await s.step("phone", cam)
    assert volume.frames[0][0][0] == 2
    assert volume.frames[0][2].shape == (60, 80)
    s.depth("phone", cam, depth(1000))  # The same exposure on a second topic.
    pose(cam, 1100, 3)
    s.depth("phone", cam, depth(1100))
    await s.step("phone", cam)
    assert [f[0][0] for f in volume.frames] == [2, 3]


async def test_a_lost_pose_comes_from_its_neighbours_only() -> None:
    s, volume, _ = shapes()
    cam = camera()
    pose(cam, 1000, 0)
    s.depth("phone", cam, depth(1033))
    await s.step("phone", cam)
    assert not volume.frames
    pose(cam, 1066, 1)
    await s.step("phone", cam)
    assert volume.frames[0][0][0] == pytest.approx(0.5, abs=0.01)
    pose(cam, 9000, 9)  # A long gap says nothing about the middle of it.
    s.depth("phone", cam, depth(5000))
    await s.step("phone", cam)
    assert len(volume.frames) == 1


async def test_a_block_is_replaced_whole_stored_and_cleared() -> None:
    s, volume, sent = shapes()
    cam = camera()
    s.depth("phone", cam, depth(1000))
    volume.changes[(0, 0, 0)] = TRIANGLE
    volume.changes[(4, 0, 0)] = EMPTY  # Never shown: nothing to say.
    await s.step("phone", cam)
    assert [(who, p.kind, p.anchor) for who, p in sent] == [("phone", "add", anchor((0, 0, 0)))]
    key = f"mesh:phone:{anchor((0, 0, 0))}"
    assert Packet.decode(s.archive.pending[key].data) == sent[0][1]
    volume.changes[(0, 0, 0)] = EMPTY
    await s.step("phone", cam)
    assert len(sent) == 1  # Too soon after the last look.
    await s.step("phone", cam, final=True)
    assert sent[1][1].kind == "remove"
    assert s.archive.pending[key].item is None


async def test_neighbours_go_together_and_apart_when_too_big() -> None:
    s, volume, sent = shapes()
    cam = camera()
    s.depth("phone", cam, depth(1000))
    volume.changes = {(0, 0, 0): TRIANGLE, (1, 0, 0): (TRIANGLE[0] + [1, 0, 0], TRIANGLE[1])}
    await s.step("phone", cam)
    # One packet, and the corner they share is one vertex.
    assert [(p.kind, len(p.values) // 3, len(p.indices)) for _, p in sent] == [("add", 5, 6)]
    points = np.random.default_rng(1).random((343, 3)).astype(np.float32)
    many = np.tile(np.arange(342).reshape(-1, 3), (11, 1))
    volume.changes = {(0, 0, 0): (points, many), (1, 0, 0): (points + 1, many)}
    await s.step("phone", cam, final=True)
    first, second = anchor((0, 0, 0)), anchor((1, 0, 0))
    assert [(p.kind, p.anchor) for _, p in sent[1:]] == [("update", first), ("add", second)]
    assert all(len(p.encode()) < 15 * 1024 for _, p in sent)
    volume.changes = {(0, 0, 0): TRIANGLE, (1, 0, 0): EMPTY}
    await s.step("phone", cam, final=True)
    assert [(p.kind, p.anchor) for _, p in sent[3:]] == [("update", first), ("remove", second)]


async def test_new_surface_goes_before_changes_and_a_look_is_bounded() -> None:
    s, volume, sent = shapes()
    cam = camera()
    s.depth("phone", cam, depth(1000))
    volume.changes = {(2 * x, 0, 0): TRIANGLE for x in range(BLOCKS + 5)}
    await s.step("phone", cam)
    assert len(sent) == BLOCKS
    await s.step("phone", cam)
    assert len(sent) == BLOCKS + 5


async def test_stop_sends_everything_and_a_dropped_phone_goes_on_with_its_volume() -> None:
    s, volume, sent = shapes()
    cam = camera()
    s.depth("phone", cam, depth(1000))
    volume.changes = {(2 * x, 0, 0): TRIANGLE for x in range(500)}
    await s.finish("phone", None)
    assert len(sent) == 500
    assert s.fuses("phone")
    await s.finish("phone", camera(scanning=False))
    assert not s.fuses("phone")


async def test_the_phones_early_batches_leave_the_store() -> None:
    s, _, _ = shapes()
    face = Packet("add", 1, values=(0, 0, 0, 1, 0, 0, 0, 1, 0), anchor=7, indices=(0, 1, 2))
    s.archive.offer("phone", face.encode())
    s.raw("phone", 7)
    s.depth("phone", camera(), depth(1000))
    assert s.archive.pending["mesh:phone:7"].item is None


async def test_browser_estimates_keep_their_own_pictures() -> None:
    s, _, _ = shapes()
    s.depth("browser", camera(), depth(1000, estimated=True))
    upright = Packet("depth", 1000, width=60, height=80, indices=(900,) * 4800)
    s.depth("browser", camera(), upright)
    assert not s.fuses("browser")


async def test_no_fusion_without_a_recording_scan() -> None:
    s, _, _ = shapes()
    s.depth("phone", camera(scanning=False), depth(1000))
    fixed = camera()
    fixed.fixed = True
    s.depth("phone", fixed, depth(1000))
    assert not s.fuses("phone")


async def test_one_bad_scan_does_not_stop_the_others(monkeypatch: pytest.MonkeyPatch) -> None:
    s, volume, sent = shapes()
    good, bad = camera(), camera()
    s.depth("good", good, depth(1000))
    s.depth("bad", bad, depth(1000))
    step = s.step

    async def flaky(sensor, *args, **kwargs):
        if sensor == "bad":
            raise RuntimeError
        await step(sensor, *args, **kwargs)

    monkeypatch.setattr(s, "step", flaky)
    volume.changes[(0, 0, 0)] = TRIANGLE
    job = asyncio.create_task(s.run({"good": good, "bad": bad}))
    await asyncio.sleep(0.4)
    job.cancel()
    assert sent
    assert s.fuses("good") and not s.fuses("bad")


# The same bytes come out of LiveLink FineDepth.swift (FineDepthTests.swift).
VECTOR = bytes.fromhex(
    "01e803000000000000040003000000803f0000004000004040000000000000000000000000000080"
    "3f0000003f0000403f0000003f0000003fe903000600010101000000000300000000000000000000"
    "00a300"
)
SURE = [[1, 1, 0, 0], [0, 1, 0, 1], [0, 0, 0, 0]]
GRID = [[1000, 1002, 0, 996], [0, 1000, 1000, 1000], [0, 0, 0, 0]]


def message(
    depth: np.ndarray, stamp: int = 2000, x: float = 0, size: int | None = None, sure: int = 2000
) -> bytes:
    """FineDepth.encode in Python."""
    h, w = depth.shape
    codes, start = np.zeros((h, w), int), 0
    for y in range(h):
        last, first = start, True
        for i in range(w):
            if value := int(depth[y, i]) // 2:
                step = value - last
                codes[y, i] = (2 * step if step >= 0 else -2 * step - 1) + 1
                start, last, first = (value if first else start), value, False
    body = np.stack([codes & 255, codes >> 8]).astype(np.uint8).tobytes()
    body += np.packbits(depth.ravel() < sure, bitorder="little").tobytes()
    squeeze = zlib.compressobj(wbits=-15)
    head = struct.pack(HEAD, 1, stamp, w, size or h, x, 0, 0, 0, 0, 0, 1, 0.7, 0.9, 0.5, 0.5)
    return head + squeeze.compress(body) + squeeze.flush()


def test_finer_depth_reads_what_the_phone_writes() -> None:
    head = struct.calcsize(HEAD)
    grid, sure = unpacked(VECTOR[head:], 4, 3)
    assert grid.tolist() == GRID and sure.astype(int).tolist() == SURE
    depth = np.random.default_rng(2).integers(150, 3500, (96, 128)).astype(np.uint16) // 2 * 2
    depth[::7, 3:60] = 0
    depth[40] = 0
    look = fine(message(depth, x=2))
    assert look is not None and look.pose is not None
    assert look.pose[0] == 2 and look.ms == 2000
    assert np.array_equal(look.depth, depth)
    assert look.sure is not None and np.array_equal(look.sure, depth < 2000)


def test_finer_depth_refuses_nonsense() -> None:
    depth = np.full((60, 80), 900, np.uint16)
    good = message(depth)
    assert fine(good) is not None
    for bad in (b"", good[:40], good[:-20], b"\2" + good[1:], message(depth, size=61)):
        assert fine(bad) is None
    assert fine(message(depth, x=float("nan"))) is None
    bomb = zlib.compressobj(wbits=-15)
    head = good[: struct.calcsize(HEAD)]
    assert fine(head + bomb.compress(bytes(50_000_000)) + bomb.flush()) is None


async def test_finer_depth_needs_no_pose_packet_and_silences_the_preview() -> None:
    s, volume, _ = shapes()
    cam = camera()
    s.fine("phone", cam, message(np.full((96, 128), 900, np.uint16), 2000, 3))
    pose(cam, 2100, 0)
    s.depth("phone", cam, depth(2100))
    await s.step("phone", cam)
    assert [(f[0][0], f[2].shape) for f in volume.frames] == [(3, (96, 128))]
    s.subjects["phone"].fine -= 3000  # It stopped coming: back to the preview.
    pose(cam, 2200, 1)
    s.depth("phone", cam, depth(2200))
    await s.step("phone", cam)
    assert volume.frames[-1][2].shape == (60, 80)


async def test_a_made_up_room_comes_out_whole() -> None:
    """Phone message, fusion, blocks: what a viewer holds at the end is the room, once."""
    s, _, sent = shapes()
    s.make = Fusion
    cam = camera()
    for i in range(12):
        at, depth_mm = room(0.05 * i, 128)
        data = bytearray(message(depth_mm, 2000 + 200 * i, sure=5000))
        struct.pack_into("<11f", data, struct.calcsize("<BQHH"), *at, *K)
        s.fine("phone", cam, bytes(data))
        await s.step("phone", cam)
    await s.finish("phone", camera(scanning=False))
    held: dict[int, Packet] = {}
    for _, p in sent:
        if p.kind == "remove":
            del held[p.anchor]
        else:
            held[p.anchor] = p
    points = np.concatenate([np.reshape(p.values, (-1, 3)) for p in held.values()])
    wall = points[(abs(points[:, 2] + 2.5) < 0.2) & (abs(points[:, 0]) < 1) & (points[:, 1] > 0)]
    assert len(wall) > 300
    assert np.median(abs(wall[:, 2] + 2.5)) < 0.01
    stored = {k: Packet.decode(c.data) for k, c in s.archive.pending.items() if c.item}
    assert stored == {f"mesh:phone:{k}": p for k, p in held.items()}


async def test_phone_batches_reach_only_their_scanning_volume_and_stop_drains() -> None:
    s, volume, sent = shapes()
    cam = camera()
    p = Packet("update", 100, tuple(TRIANGLE[0].ravel()), anchor=1, indices=(0, 1, 2))
    s.mesh("phone", cam, p.encode())
    assert not s.fuses("phone") and "mesh:phone:1" in s.archive.pending
    s.depth("phone", cam, depth(1000))
    assert s.archive.pending["mesh:phone:1"].item is None
    p.ms = 500
    s.mesh("phone", cam, p.encode())
    s.mesh("phone", camera(False), p.encode())
    s.mesh("other", cam, p.encode())
    assert not volume.batches  # Native work stays off the event loop.
    await s.finish("phone", camera(False))
    assert [Packet.decode(b).ms for b in volume.batches] == [100, 500]
    assert not sent


async def test_no_phone_batches_keeps_depth_only_work() -> None:
    s, volume, _ = shapes()
    cam = camera()
    pose(cam, 123)
    s.depth("phone", cam, depth(123))
    await s.finish("phone", cam)
    assert len(volume.frames) == 1 and not volume.batches


async def test_fill_bench_replays_fine_depth_and_mesh_together(tmp_path) -> None:
    from bench import fill_bench, rough, scan, shape_bench, surface
    from bench.provisional_bench import message as sampled
    from bench.room import bundle

    bundle(tmp_path)
    log = scan.frames(tmp_path)
    batch = (tmp_path / "previews" / "1").read_bytes()
    stream = [(0.1, batch)]
    replay = fill_bench.replay(log, stream)
    mesh = surface.join(replay.parts.values())
    scores = fill_bench.score(mesh, *rough.reference(log))
    assert len(replay.times) == 6 and 0 < scores[0] <= 1 and 0 <= scores[3] < 1
    mm, sure, *_ = sampled(log[0])
    look = fine(shape_bench.encode(log[0], 0))
    assert look and look.sure is not None
    assert np.array_equal(look.depth, mm) and np.array_equal(look.sure, sure)

    class Measured(Fusion):
        def fill(self, data: bytes) -> None:
            received.append(data)
            super().fill(data)

    received: list[bytes] = []
    traffic = await shape_bench.measure(log, Measured, stream)
    assert received == [batch]
    assert traffic.buckets.total() >= traffic.live.total() > 0
