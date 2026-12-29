"""Room-scale invariants for the live builder. No recorded observations."""

from collections import Counter
from time import perf_counter

import numpy as np
import pytest

from bench.room import POSE, K, room
from buildup.fusion import MAX_DEPTH_M, Fusion
from protocol import Packet


def drain(fusion, scene, limit=17):
    seen = set()
    while batch := fusion.dirty(limit):
        assert len(batch) <= limit
        for key, vertices, faces in batch:
            assert key not in seen
            seen.add(key)
            assert len(key) == 3 and all(type(i) is int for i in key)
            assert vertices.shape[1:] == faces.shape[1:] == (3,)
            assert vertices.dtype == np.float32 and faces.dtype == np.uint16
            if len(faces):
                assert np.isfinite(vertices).all()
                assert faces.max() < len(vertices)
                assert 22 + vertices.nbytes + faces.nbytes < 15 * 1024
                scene[key] = (vertices, faces)
            else:
                assert not len(vertices)
                del scene[key]
    return seen


@pytest.mark.parametrize("width", [64, 80, 128, 256])
def test_room(width):
    volume = Fusion()
    scene = {}
    for t in [-0.25, 0, 0.25]:
        pose, z = room(t, width)
        volume.integrate(pose, K, z)
        assert not volume.dirty(0)
        drain(volume, scene)
    triangles = np.concatenate([v[f] for v, f in scene.values()])
    assert len(triangles) > 1000
    x, y, z = triangles.mean(axis=1).T
    assert not np.any((abs(x - 0.55) < 0.25) & (abs(y - 0.42) < 0.26) & (z < -2.4))
    assert (abs(z + 1.17) < 0.04).any() and (abs(z + 2.5) < 0.04).any()
    # No long curtain joining the table to the wall.
    assert np.linalg.norm(np.diff(triangles[:, [0, 1, 2, 0]], axis=1), axis=2).max() < 0.09
    assert not ((abs(x) < 0.3) & (abs(y) < 0.45) & (z < -1.92) & (z > -2.4)).any()


def test_seams_and_replacement():
    volume = Fusion(block=11)  # force non-coincident publication/storage seams
    scene = {}
    for depth in [1740, 1750, 1760]:
        volume.integrate(POSE, K, np.full((60, 80), depth, np.uint16))
        drain(volume, scene, 1)
    edges = Counter()
    owners = {}
    for key, (v, f) in scene.items():
        for tri in v[f].tolist():
            for a, b in zip(tri, tri[1:] + tri[:1], strict=True):
                edge = tuple(sorted([tuple(a), tuple(b)]))
                edges[edge] += 1
                owners.setdefault(edge, set()).add(key)
    shared = 0
    for edge, n in edges.items():
        if all(abs(p[0]) < 1 and abs(p[1]) < 0.75 for p in edge):
            assert n == 2
            shared += len(owners[edge]) == 2
    assert shared > 100
    assert not volume.dirty(1)


def test_carve_table_and_replay():
    volume = Fusion()
    scene = {}
    for table in [True, False]:
        pose, mm = room(0, table=table)
        for _ in range(8):
            volume.integrate(pose, K, mm)
        drain(volume, scene)
        xyz = np.concatenate([v for v, _ in scene.values()])
        assert (
            bool(((abs(xyz[:, 0]) < 0.3) & (abs(xyz[:, 1]) < 0.45) & (xyz[:, 2] > -1.9)).any())
            == table
        )
        if table:
            before = set(scene)
    assert before - set(scene)


def test_no_untrusted_surfaces():
    v = Fusion()
    far = np.full((60, 80), int(MAX_DEPTH_M * 1000) + 1, np.uint16)
    speck = np.zeros_like(far)
    speck[5:10, 10:15] = 900
    # The oblique plane is nearly parallel to the viewing direction.
    slope = np.zeros_like(far)
    slope[:, 36:44] = (1400 / (1 - 0.10 * np.arange(-4, 4))).astype(np.uint16)
    for depth in (far, speck, slope, np.zeros_like(far)):
        for _ in range(4):
            v.integrate(POSE, K, depth)
            assert not v.dirty(1)
    plane = np.full_like(far, 2000)
    for _ in range(3):
        v.integrate(POSE, K, plane, weight=0.5)
    assert not v.dirty(1)
    v.integrate(POSE, K, plane, weight=0.5)
    assert v.dirty(1)


def test_worst_packet():
    # Checkerboard signs: all 3 outgoing edges at every lattice point
    # cross. Emit both triangles of each quad and all 7^3 cell vertices.
    ids = np.arange(7**3).reshape(7, 7, 7)
    faces = []
    for axis in range(3):
        for q in np.ndindex(6, 6, 6):
            a = np.array(q) + 1
            u, v = np.eye(3, dtype=int)[[(axis + 1) % 3, (axis + 2) % 3]]
            faces.extend(ids[tuple(t)] for t in [a, a - u, a - u - v, a, a - u - v, a - v])
    data = Packet("update", 1, (0.0,) * (3 * ids.size), indices=tuple(faces)).encode()
    assert len(data) == 11914 < 15 * 1024
    assert max(Packet.decode(data).indices) == 342


@pytest.mark.timing
def test_frame_time():
    frames = [room(t) for t in np.linspace(-1, 1, 24)]
    v = Fusion()
    times = []
    for p, d in frames:
        start = perf_counter()
        v.integrate(p, K, d)
        while v.dirty(256):
            pass
        times.append((perf_counter() - start) * 1000)
    print("integrate + full drain ms (p50/p95)", np.percentile(times, [50, 95]))
    assert np.median(times) < 200


def test_benchmark(tmp_path):
    import csv
    import json

    from PIL import Image

    from bench import scan
    from bench.fusion_bench import run
    from bench.room import bundle

    root = tmp_path / "capture"
    out = tmp_path / "report"
    bundle(root)
    log = scan.frames(root)
    frame = log[0]
    native = frame.read(None, False)
    assert np.allclose(frame.pose, room(-1)[0])
    assert np.allclose(frame.k, K)
    assert [len(list(scan.sample(log, hz))) for hz in (3, 5, 10, 15)] == [4, 6, 11, 16]
    for width in (80, 128, 256):
        height = width * 3 // 4
        yy, xx = np.mgrid[:height, :width]
        raw = frame.read(width, False)
        assert np.array_equal(
            raw,
            native[((yy + 0.5) * 192 / height).astype(int), ((xx + 0.5) * 256 / width).astype(int)],
        )
        assert (frame.read(width, True) != raw).any()
    run(root, out, sizes=(3,), rates=(5,), widths=(80,))
    with (out / "range.csv").open() as stream:
        bins = list(csv.DictReader(stream))
    assert any(int(s["paired_within_50mm"]) for s in bins)
    assert all(int(s["paired_within_50mm"]) <= int(s["paired"]) <= int(s["returns"]) for s in bins)
    rows = (out / "results.md").read_text()
    assert "| stored |" in rows and "| anchors |" in rows and "80x60-5Hz-3cm-high" in rows
    with (out / "80x60-5Hz-3cm-raw.csv").open() as stream:
        seconds = list(csv.DictReader(stream))
    assert len(seconds) == 2 and sum(int(s["frames"]) for s in seconds) == 6
    assert int(seconds[-1]["triangles"]) > 1000
    assert int(seconds[-1]["total_bytes"]) == sum(int(s["bytes"]) for s in seconds)
    for variant in ["reference", "anchors", "stored", "80x60-5Hz-3cm-raw", "80x60-5Hz-3cm-high"]:
        for i in range(3):
            with Image.open(out / f"{variant}-{i}.png") as image:
                assert image.size == (480, 360)
                assert len(image.getcolors(10000)) > 1
    with (root / "session.jsonl").open("a") as journal:
        event = {
            "anchors": {
                "time": 11,
                "changed": [],
                "removed": ["00000000-0000-4000-8000-000000000001"],
            }
        }
        print(json.dumps({"event": event}), file=journal)
    assert list(scan.anchors(root))[-1][2] is None


@pytest.mark.parametrize("width", [80, 128, 192])
def test_reject_small_discontinuity_and_keep_static_plane(width):
    v = Fusion()
    z = np.full((width * 3 // 4, width), 2500, np.uint16)
    z[:, width // 2 :] = 2650
    for _ in range(2):
        v.integrate(POSE, K, z)
    scene = {}
    drain(v, scene)
    xyz = np.concatenate([verts[faces].reshape(-1, 3) for verts, faces in scene.values()])
    assert not ((xyz[:, 2] < -2.52) & (xyz[:, 2] > -2.63)).any()
    v.integrate(POSE, K, z)
    assert not v.dirty(1)


def test_confidence_pinholes_do_not_erase_wall_or_bridge_edges():
    from buildup.fusion import _trusted

    depth = np.full((60, 80), 1800, np.uint16)
    depth[10:50:4, 10:70:4] = 0
    depth[20:30, 20:30] = 0
    depth[:, 60:] = 2200
    depth[10, 59] = 0
    z = _trusted(depth, np.array(K) * [80, 60, 80, 60])
    assert z[10, 10] > 0 and z[10, 11] > 0
    assert not z[20:30, 20:30].any()
    assert not z[10, 59] and not z[10, 60]


def test_distant_sheet_does_not_publish():
    v = Fusion()
    for _ in range(4):
        v.integrate(POSE, K, np.full((60, 80), 3800, np.uint16))
    assert not v.dirty(1)


def test_first_use_batches_and_visible_leftovers():
    from bench import rebuild
    from bench.fusion_bench import archive

    v = np.array([[-0.1, -0.1, -2], [0.1, -0.1, -2], [0, 0.1, -2]], dtype="f")
    f = np.array([[2, 0, 1]], dtype=int)
    first, last = rebuild.cut((v, np.tile(f, (301, 1))))
    assert len(first[1]) == 300 and len(last[1]) == 1
    assert np.array_equal(first[0], v[[2, 0, 1]])
    assert last[1].tolist() == [[0, 1, 2]]

    events = [(0.0, "a", (v, f), 64), (1.0, "a", (v + [1.0, 0, 0], f), 64)]
    pose = np.asarray(POSE)
    view = archive(rebuild.leftovers(events, pose, []))
    assert len(view.parts) == 2
    assert sum(s.sent for s in view.seconds.values()) == 128
    events.append((2.0, "b", (v + [0, 0, 0.05], f), 64))
    view = archive(rebuild.leftovers(events, pose, []))
    # Normal drift alone does not trigger a revisit if the boxes miss.
    assert len(view.parts) == 3
    events.append((3.0, "b", (v, f), 64))
    view = archive(rebuild.leftovers(events, pose, []))
    assert set(view.parts) == {"a", "b"}

    class Look:
        time = 1.5
        k = K
        pose = np.array(POSE)

        def read(self, width, confident):
            return np.full((60, 80), 3000, np.uint16)

    view = archive(rebuild.leftovers(events[:2], pose, [Look()]))
    assert set(view.parts) == {"a"}


def test_snapshot_rebuild_uses_scene_bounds_and_one_visit(tmp_path):
    import json

    from bench import rebuild, room, scan

    room.bundle(tmp_path)
    when = "2000-01-01T00:00:00Z"
    (tmp_path / "manifest.json").write_text(json.dumps({"startedAt": when}))
    v, f = next(scan.anchors(tmp_path))[2]
    data = {
        "scans": [{"startedAt": when, "sensorId": "fake", "pose": [1, 2, 3, 0, 0, 0, 1]}],
        "elements": [
            {
                "id": f"mesh:{name}:1",
                "class": "chunk",
                "bounds": rebuild.bounds(v + [1, 2, 3]).tolist(),
                "deviceMs": 946684801000,
            }
            for name in ["ignore", "fake"]
        ],
    }
    snapshot = tmp_path / "snapshot.json"
    snapshot.write_text(json.dumps(data))
    events, pose, residual = rebuild.match(tmp_path, snapshot, None)
    assert len(events) == 1 and events[0][0] == 1
    assert events[0][-1] == 22 + 12 * len(v) + 6 * len(f)
    assert residual[0] < 1e-6 and pose[0] == 1

    from bench.fill_bench import batches

    ((elapsed, data),) = batches(tmp_path, snapshot)
    packet = Packet.decode(data)
    assert elapsed == 1 and packet.kind == "add"
    assert np.array_equal(np.reshape(packet.values, (-1, 3)), v)
    assert np.array_equal(np.reshape(packet.indices, (-1, 3)), f)


def test_agreement_needs_two_translated_views_and_high_confidence(tmp_path):
    from bench import agreement, room, scan

    room.bundle(tmp_path)
    frames = scan.frames(tmp_path)
    report = tmp_path / "range.csv"
    assert len(agreement.measure(frames, report)) > 0
    assert not len(agreement.measure(frames[:2], report))
    for frame in frames:
        frame.pose = frames[0].pose
    assert not len(agreement.measure(frames, report))
    for frame in scan.frames(tmp_path):
        np.ones((192, 256), "u1").tofile(tmp_path / frame.depth["confidence"])
    assert not len(agreement.measure(scan.frames(tmp_path), report))


def test_depth_payload_row_reset_signed_deltas_and_quantization():
    import struct
    import zlib

    from bench.depth import decode, encode

    mm = np.array([[0, 65535, 0, 101], [100, 103, 100, 0]], np.uint16)
    payload = encode(mm)
    assert zlib.decompress(payload) == struct.pack("<8h", 0, 32767, -32767, 50, 50, 1, -1, -50)
    assert np.array_equal(decode(payload, mm.shape), mm & 65534)
    with pytest.raises(ValueError):
        encode(mm.astype(float))


@pytest.mark.parametrize("width", [80, 128, 192])
def test_silhouette_support_stops_on_the_near_side(width):
    from buildup.fusion import _trusted

    h, mid = width * 3 // 4, width // 2
    mm = np.full((h, width), 2500, np.uint16)
    mm[:, mid:] = 2650
    mm[: h // 2, mid:] = 0
    pixels = np.array(K) * [width, h, width, h]
    z = _trusted(mm, pixels)
    rows = [h // 4, 3 * h // 4]
    assert np.all(z[rows, mid - 1] == (0 if width == 80 else 2.5))
    assert not z[:, mid].any()
    assert not z[: h // 2, mid:].any()
    # A one-pixel ledge at a third depth has no supporting interior.
    mm[:, mid - 1] = 2000
    assert not _trusted(mm, pixels)[:, mid - 1].any()


def test_rims_count_only_consecutive_missing_pixels():
    from bench.depth import rims

    # One foreground edge, one gap. At 2 m and fx = 100, each pixel is 2 cm.
    mm = np.array([[2200, 2000, 2000, 2000, 2000, 0]], np.uint16)
    trusted = np.array([[0, 0, 0, 2, 0, 0]])
    jumps, gaps = rims(mm, trusted, np.array([100, 100, 3, 0]))
    assert jumps.tolist() == [4]
    assert gaps.tolist() == [2]


def test_compressed_replay(tmp_path, capsys):
    from bench import depth, depth_bench, room, scan

    room.bundle(tmp_path)
    frame = scan.frames(tmp_path)[0]
    y, x = np.mgrid[:96, :128]
    assert np.array_equal(depth.sample(frame, 128), frame.read(None, True)[2 * y + 1, 2 * x + 1])
    depth_bench.run(tmp_path, widths=(128,), rates=(15,), sizes=(3,))
    output = capsys.readouterr().out
    assert "128 15 3" in output and "0/16" in output and "jump rim cm" in output


def test_sampling_repeated_rows_keeps_the_requested_intermediate_grid():
    from bench.scan import nearest

    rows = np.arange(144, dtype=np.uint16)[:, None]
    intermediate = nearest(rows, 256)
    assert intermediate.shape == (192, 256)
    assert intermediate[:4, 0].tolist() == [0, 1, 1, 2]
    assert nearest(intermediate, 128)[:2, 0].tolist() == [1, 2]
    assert nearest(rows, 128)[:2, 0].tolist() == [0, 2]


def observe(volume, mm, high, n=1, weight=1.0):
    # A narrow field keeps the distant-wall tests small.
    grid = np.full((48, 64), mm, np.uint16)
    for _ in range(n):
        volume.integrate(POSE, (3, 4, 0.5, 0.5), grid, weight, np.full_like(grid, high, bool))


@pytest.mark.parametrize("mm,high", [(1800, False), (3890, True), (5900, True)])
def test_provisional_needs_repeated_agreement(mm, high):
    volume = Fusion()
    observe(volume, mm, high, 4)
    assert not volume.dirty(1)
    observe(volume, mm, high, 20)
    assert volume.dirty(1)


def test_inconsistent_medium_returns_do_not_build_a_midpoint():
    volume = Fusion()
    for _ in range(15):
        for mm in (1700, 1770):
            observe(volume, mm, False)
    assert not volume.dirty(1)


def test_provisional_range_and_falloff():
    def delay(mm, high):
        volume = Fusion()
        for n in range(1, 41):
            # Fractional frames distinguish gains that both take five unit looks.
            observe(volume, mm, high, weight=0.9)
            if volume.dirty(1):
                return n
        return None

    for high, close, far, beyond in [(True, 3600, 5900, 6100), (False, 1200, 2400, 2600)]:
        assert 4 < delay(close, high) < delay(far, high)
        assert delay(beyond, high) is None


def test_provisional_cannot_move_or_carve_even_minimally_trusted_surface():
    volume = Fusion()
    observe(volume, 1700, True, 2)
    scene = {}
    assert drain(volume, scene)
    for mm, high in [(1740, False), (2200, False), (4200, True)]:
        observe(volume, mm, high, 30)
        changes = drain(volume, scene)
        assert all(key[2] * 0.18 < -2 for key in changes)


@pytest.mark.parametrize("mm", [1740, 2200])
def test_trusted_look_displaces_saturated_provisional(mm):
    volume = Fusion()
    observe(volume, 1700, False, 100)
    scene = {}
    assert drain(volume, scene)
    observe(volume, mm, True, 2)
    drain(volume, scene)
    z = np.concatenate([v[f, 2].ravel() for v, f in scene.values()])
    assert np.all(abs(z + mm / 1000) < 0.005)


def test_provisional_clear_look_is_weak_but_eventually_removes_foreground():
    volume = Fusion()
    observe(volume, 1700, False, 22)
    scene = {}
    drain(volume, scene)
    before = set(scene)
    assert before
    observe(volume, 2300, False, 4)
    drain(volume, scene)
    assert before <= set(scene)
    observe(volume, 2300, False, 20)
    drain(volume, scene)
    assert before.isdisjoint(scene)


def test_sure_is_a_matching_bool_grid_and_missing_depth_is_unknown():
    volume = Fusion()
    mm = np.zeros((48, 64), np.uint16)
    for invalid in (mm, np.ones((64, 48), bool)):
        with pytest.raises(ValueError):
            volume.integrate(POSE, K, mm, sure=invalid)
    for _ in range(20):
        volume.integrate(POSE, K, mm, sure=np.zeros_like(mm, bool))
    assert not volume.dirty(1)


def test_mixed_support_does_not_upgrade_medium_or_leak_into_trusted_hits():
    from buildup.fusion import _observations

    depth = np.full((96, 128), 1800, np.uint16)
    sure = np.ones_like(depth, bool)
    sure[30, 20] = False
    depth[30, 20] += 20
    pixels = np.array(K) * [128, 96, 128, 96]
    z, gain = _observations(depth, pixels, sure)
    assert 0 < gain[30, 20] < 1 and z[30, 20] > 1.81
    assert gain[30, 21] == 1 and z[30, 21] == np.float32(1.8)
    depth[30, 20] = 4000
    assert not _observations(depth, pixels, sure)[0][30, 20]


def test_piece_grows_across_keys_and_does_not_blink_on_threshold():
    # Centre the patch on a four-packet junction.
    volume = Fusion(block=11)
    scene = {}
    lens = (69 / 128, 69 / 96, 0.5, 0.5)

    def patch(radius, clear=False):
        mm = np.zeros((96, 128), np.uint16)
        mm[48 - radius : 48 + radius, 64 - radius : 64 + radius] = 1920
        if clear:
            mm = np.where(mm, 0, 2900).astype(np.uint16)
        for _ in range(4):
            volume.integrate(POSE, lens, mm)
        drain(volume, scene, 1)
        return {k: f for k, (_, f) in scene.items() if k[2] == -11}

    assert not patch(3)
    big = patch(4)
    assert len(big) == 4
    # Carve back below the threshold. Surviving quads must stay shown
    # through repeated expansion/contraction around the admission threshold.
    for _ in range(2):
        small = patch(3, True)
        assert small.keys() == big.keys()
        assert sum(map(len, small.values())) < 24
        assert patch(4).keys() == big.keys()
    assert not patch(0, True)


def test_provisional_replay_preserves_medium_and_splits_reach(tmp_path, capsys):
    from bench import provisional_bench as bench
    from bench import room, scan

    room.bundle(tmp_path)
    frame = scan.frames(tmp_path)[0]
    mm, sure, *_ = bench.message(frame)
    assert np.any((mm > 0) & ~sure)
    assert np.array_equal(mm, frame.read(128, False) & 65534)
    assert np.array_equal(sure, frame.read(128, True) > 0)
    assert bench.split(np.array([False, True, True]), np.array([True, True, False])) == (
        2 / 3,
        1 / 2,
        1,
    )
    bench.run(tmp_path)
    assert "0/6 over" in capsys.readouterr().out


# A horizontal panel cut from a single face list, observed looking straight down.
DOWN = (-np.sqrt(0.5), 0, 0, np.sqrt(0.5))


def panel(stamp, y=-1.8, x=0.0, key=1):
    v = [(x + i * 0.03, y, -j * 0.03) for j in range(-5, 6) for i in range(-6, 7)]
    faces = []
    for j in range(10):
        for i in range(12):
            a = i + 13 * j
            faces.extend([a, a + 1, a + 14, a, a + 14, a + 13])
    return Packet("update", stamp, tuple(np.ravel(v)), key, indices=tuple(faces)).encode()


def floor_look(volume, mm=1800, *, hole=False, x=0.0, high=True):
    grid = np.full((96, 128), mm, np.uint16)
    if hole:
        grid[36:60, 50:78] = 0
    volume.integrate(
        (x, 0, 0, *DOWN), (2, 8 / 3, 0.5, 0.5), grid, sure=np.full_like(grid, high, bool)
    )


def points(scene, x=0.0):
    xyz = np.concatenate([v[f].reshape(-1, 3) for v, f in scene.values()])
    return xyz[(abs(xyz[:, 0] - x) < 0.045) & (abs(xyz[:, 2]) < 0.03)]


def test_fill_needs_repeat_in_space_not_a_batch_number():
    volume = Fusion()
    scene = {}
    for _ in range(2):
        floor_look(volume, hole=True)
        floor_look(volume, hole=True, x=1)
    drain(volume, scene)
    assert not len(points(scene)) and not len(points(scene, 1))
    volume.fill(panel(100))
    volume.fill(panel(100, key=2))  # Same observation, overlapping cut.
    volume.fill(panel(500, x=1))
    assert not volume.dirty(1)
    volume.fill(panel(900, x=1, key=3))
    drain(volume, scene)
    assert not len(points(scene)) and len(points(scene, 1))
    volume.fill(panel(1200, x=2, key=3))
    volume.fill(Packet("remove", 1400, anchor=3).encode())
    assert not drain(volume, scene)  # A recut or merge cannot reopen the hole.


@pytest.mark.parametrize("high", [True, False])
def test_first_depth_replaces_fill_without_a_hole_and_carving_sticks(high):
    volume = Fusion()
    scene = {}
    for _ in range(2):
        floor_look(volume, hole=True)
    drain(volume, scene)
    assert not len(points(scene))
    for stamp in (100, 500):
        volume.fill(panel(stamp))
    drain(volume, scene)
    assert len(points(scene))
    floor_look(volume, 1770, high=high)
    drain(volume, scene)
    centre = points(scene)
    assert len(centre) and np.all(abs(centre[:, 1] + 1.77) < 0.003)
    for stamp in (1000, 1500):
        volume.fill(panel(stamp))
    assert not drain(volume, scene)
    for _ in range(3):
        floor_look(volume, 2400)
    drain(volume, scene)
    for stamp in (2000, 2500):
        volume.fill(panel(stamp))
    drain(volume, scene)
    assert np.all(points(scene)[:, 1] < -2.3)


@pytest.mark.parametrize("height", [-1.805, -1.835])
def test_fill_extends_depth_with_a_single_welded_surface(height):
    from bench.surface import join, loose

    volume = Fusion(block=11)
    for _ in range(3):
        floor_look(volume, 1785, hole=True)
    scene = {}
    drain(volume, scene)
    assert not len(points(scene))
    original = {tuple(p) for v, f in scene.values() for p in v[f].reshape(-1, 3)}
    for stamp in (100, 500):
        volume.fill(panel(stamp, y=height))
    drain(volume, scene)
    xyz, faces = join(scene.values())
    assert original <= set(map(tuple, xyz[faces].reshape(-1, 3)))
    assert len(points(scene))
    assert loose((xyz, faces))[0] == 0
    # Exactly one layer. No vertical step or coincident second sheet at the join.
    a, b, c = xyz[faces].transpose(1, 0, 2)
    # The transition must ramp over adjacent cells, not form a cliff.
    normals = np.cross(b - a, c - a)
    assert (normals[:, 1] > np.linalg.norm(normals[:, [0, 2]], axis=1)).all()


def test_mesh_cannot_change_an_existing_depth_surface_or_the_no_mesh_path():
    baseline, candidate = Fusion(), Fusion()
    for volume in (baseline, candidate):
        for _ in range(2):
            floor_look(volume)
    for stamp in (100, 500):
        candidate.fill(panel(stamp, y=-1.84))
    expected, actual = {}, {}
    drain(baseline, expected)
    drain(candidate, actual)
    assert actual.keys() == expected.keys()
    for key, mesh in actual.items():
        for a, b in zip(mesh, expected[key], strict=True):
            assert np.array_equal(a, b)


def test_only_repeated_mesh_inside_a_depth_gap_can_add_geometry():
    volume = Fusion()
    # No measured surroundings. Neither an unsupported island nor an old
    # retransmission is a gap in the observed surface.
    for stamp in (100, 500):
        volume.fill(panel(stamp))
    assert not volume.dirty(1)
    for _ in range(2):
        floor_look(volume, hole=True)
    scene = {}
    drain(volume, scene)
    volume.fill(panel(1000))
    volume.fill(panel(900))
    assert not drain(volume, scene)
    assert not len(points(scene))


@pytest.mark.parametrize("depth", [1740, 1860])
def test_first_look_keeps_a_filled_gap_when_the_crossing_changes_cells(depth):
    volume = Fusion()
    for _ in range(2):
        floor_look(volume, hole=True)
    scene = {}
    for stamp in (100, 500):
        volume.fill(panel(stamp))
    drain(volume, scene)
    assert len(points(scene))
    floor_look(volume, depth)
    drain(volume, scene)
    centre = points(scene)
    assert len(centre) and np.all(abs(centre[:, 1] + depth * 0.001) < 0.003)


def test_provisional_free_space_can_also_carve_phone_only_fill():
    volume = Fusion()
    for _ in range(2):
        floor_look(volume, hole=True)
    scene = {}
    for stamp in (100, 500):
        volume.fill(panel(stamp))
    drain(volume, scene)
    assert len(points(scene))
    for _ in range(30):
        floor_look(volume, 2400, high=False)
    drain(volume, scene)
    assert len(points(scene)) and np.all(points(scene)[:, 1] < -2.3)


def test_late_batch_cannot_turn_a_retransmission_into_a_second_vote():
    volume = Fusion()
    for _ in range(2):
        floor_look(volume, hole=True)
    drain(volume, {})
    for stamp in (1000, 300, 1000):
        volume.fill(panel(stamp))
    assert not volume.dirty(1)


def test_bad_batches_and_unconfirmed_cuts_cannot_seed_fill():
    volume = Fusion()
    for _ in range(2):
        floor_look(volume, hole=True)
    scene = {}
    drain(volume, scene)
    for data in (
        b"",
        panel(100)[:-1],
        panel(100, y=np.nan),
        panel(100, x=np.inf),
        panel(100) + bytes(15000),
        Packet("pose", 100, POSE).encode(),
        Packet("remove", 100, anchor=1).encode(),
    ):
        volume.fill(data)
    volume.fill(panel(500))
    assert not drain(volume, scene)


def test_a_single_depth_before_repeat_keeps_its_distance():
    volume = Fusion()
    for _ in range(2):
        floor_look(volume, hole=True)
    floor_look(volume, 1770, high=False)
    scene = {}
    drain(volume, scene)
    assert not len(points(scene))
    volume.fill(panel(100))
    volume.fill(panel(500))
    drain(volume, scene)
    centre = points(scene)
    assert len(centre) and np.all(abs(centre[:, 1] + 1.77) < 0.003)


async def test_shapes_sends_and_archives_the_same_filled_gap():
    from buildup.mesh import MeshArchive
    from buildup.shape import Shapes
    from buildup.worker import Camera

    held = {}

    async def send(envelope):
        packet = Packet.decode(envelope[envelope[0] + 1 :])
        if packet.kind == "remove":
            held.pop(packet.anchor)
        else:
            held[packet.anchor] = packet

    def visible():
        return points(
            {
                key: (np.reshape(p.values, (-1, 3)), np.reshape(p.indices, (-1, 3)))
                for key, p in held.items()
            }
        )

    camera = Camera(scanning=True, k=np.array([2, 8 / 3, 0.5, 0.5]))
    shapes = Shapes(Fusion, MeshArchive(None), send)
    grid = np.full((96, 128), 1800, np.uint16)
    grid[36:60, 50:78] = 0
    for stamp in (100, 300):
        camera.geometry(Packet("pose", stamp, (0, 0, 0, *DOWN)))
        shapes.depth(
            "phone",
            camera,
            Packet("depth", stamp, indices=tuple(grid.ravel()), width=128, height=96),
        )
    shapes.mesh("phone", camera, panel(400))
    await shapes.step("phone", camera, final=True)
    assert not len(visible())
    shapes.mesh("phone", camera, panel(800, key=2))
    await shapes.finish("phone", camera)
    assert len(visible())
    assert all(key >= 1 << 21 for key in held)
    assert {
        key: Packet.decode(change.data)
        for key, change in shapes.archive.pending.items()
        if change.item
    } == {f"mesh:phone:{key}": p for key, p in held.items()}
