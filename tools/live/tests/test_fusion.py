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


def test_reject_small_discontinuity_and_keep_static_plane():
    v = Fusion()
    z = np.full((60, 80), 2500, np.uint16)
    z[:, 40:] = 2650
    for _ in range(2):
        v.integrate(POSE, K, z)
    scene = {}
    drain(v, scene)
    xyz = np.concatenate([verts[faces].reshape(-1, 3) for verts, faces in scene.values()])
    assert not ((xyz[:, 2] < -2.52) & (xyz[:, 2] > -2.63)).any()
    v.integrate(POSE, K, z)
    assert not v.dirty(1)
