import numpy as np
import pytest

from change.geometry import Box
from movers.detector import Detection
from movers.single import Mount, Tracks, Trigger


def test_exposure_noise_and_slow_motion():
    gate = Trigger()
    rng = np.random.default_rng(91)
    room = rng.integers(30, 150, (180, 320, 3), dtype=np.uint8)
    assert gate.wake(room)
    assert not gate.wake(room)
    for exposure in [0, 20, 45, 60] * 5:
        assert not gate.wake(room + exposure + rng.integers(0, 10, room.shape, dtype=np.uint8))
    wakes = []
    for step in range(31):
        image = room.copy()
        image[30:75, 60:100] += step
        wakes.append(gate.wake(image))
    assert any(wakes)
    assert not gate.wake(image)


def test_crossing_and_missed_observation():
    tracks = Tracks()

    def step(ms, *points):
        tracks.step(ms, f"cam:{ms}", [("person", np.array([x, 0.0, 0.0])) for x in points])
        return [t.element() for t in tracks.active]

    a, b = step(0, -0.8, 0.8)
    step(400, -0.4, 0.4)
    held, other = step(800)
    assert held["provenance"] == "observed" and held["evidenceRefs"] == ["cam:400"]
    assert held["pose"][0] == -0.4 and other["pose"][0] == 0.4
    right, left = step(1200, -0.4, 0.4)
    assert right["pose"][0] > 0.3 and right["id"] == a["id"]
    assert left["pose"][0] < -0.3 and left["id"] == b["id"]
    assert step(3000) == []


def test_stationary_retention_and_class_gate():
    tracks = Tracks()
    point = np.zeros(3)
    tracks.step(0, "a", [("pet", point)])
    first = tracks.active[0].key
    tracks.step(10000, "b", [("pet", point), ("person", point)])
    assert [t.kind for t in tracks.active] == ["pet", "person"]
    assert tracks.active[0].key == first


def test_radial_contact_on_shifted_finite_floor_and_height_prior():
    cal = {
        "pose": [0, 1.0, 0, 0, 0, 0, 1],
        "resolution": [640, 360],
        "intrinsics": [300, 300, 299.5, 179.5],
        "distortion": [-0.14, 0.03, 0, 0, 0],
        "quality": 0.8,
        "registration": "registered",
    }
    mount = Mount.read(cal)
    assert mount is not None
    floor = Box("floor", (0, -1.05, -4), (4, 0.1, 2), 0, 0.3)
    r2 = (1 + 4) / 16
    scale = 1 - 0.14 * r2 + 0.03 * r2 * r2
    u, v = (300 + 75 * scale) / 640, (180 + 150 * scale) / 360
    d = Detection("pet", u - 0.05, v - 0.1, u + 0.05, v)
    assert mount.place(d, [floor]) == pytest.approx([1, -1, -4], abs=0.001)
    assert mount.place(d, []) is None
    assert mount.place(d, [Box("floor", (6, -1.05, -4), (4, 0.1, 2), 0)]) is None
    cal["distortion"] = None
    pinhole = Mount.read(cal)
    assert pinhole is not None
    # Bottom cut by the frame. Recover a standing head at 1.72 m above the floor.
    clipped = Detection("person", 0.43, (180 + 42) / 360, 0.51, 1.0)
    assert pinhole.place(clipped, [Box("floor", (0, -1.05, -2), (4, 0.1, 2), 0)]) == pytest.approx(
        [0.005333333, -1, -2], abs=0.001
    )


def test_seated_range_and_pet_support():
    from change.view import Camera

    mount = Mount(Camera((0, 2, 0, 0, 0, 0, 1), (0.5, 1.0, 0.5, 0.3)), (0.0, 0.0))
    floor = Box("floor", (0, -0.1, -4), (6, 0.2, 6), 0)
    bed = Box("bed", (0, 0.25, -3), (2, 0.5, 2), 0)
    # Head at 1.25 m and 4 m range. Seat occludes the last 15 cm.
    seat = Detection("person", 0.46, 0.4875, 0.54, 0.7625)
    assert mount.place(seat, [floor]) == pytest.approx([0, 0, -4])
    assert mount.place(Detection("pet", 0.45, 0.6, 0.55, 0.8), [floor, bed]) == pytest.approx(
        [0, 0.5, -3]
    )


def test_picture_depth_requires_a_finite_face_and_checks_floor_before_head_prior():
    from change.view import Camera

    mount = Mount(Camera((0, 1.8, 0, 0, 0, 0, 1), (0.5, 1.0, 0.5, 0.25)), (0, 0))
    floor = Box("floor", (0, -0.05, -5), (6, 0.1, 10), 0)
    panel = Box("wall", (0, 1.35, -4.02), (2.2, 2.7, 0.04), 0)
    # A small standing figure would need to be behind the scan to reach adult size.
    small = Detection("person", 0.47, 0.39, 0.53, 0.71)
    floating = Detection("person", 0.48, 0.3, 0.52, 0.52)
    for box in [small, floating]:
        assert mount.place(box, [floor, panel]) is None
        side = Box("wall", (2, 1.35, -4.02), panel.size, 0, 0.2)
        assert mount.place(box, [floor, side]) is not None
    in_front = Detection("person", 0.45, 0.28, 0.55, 0.85)
    assert mount.place(in_front, [floor, panel]) == pytest.approx([0, 0, -3])
    # A person's feet in front of a wall are also a good constraint for a seat.
    seated = Detection("person", 0.445, 0.39, 0.555, 0.85)
    assert mount.place(seated, [floor, panel]) == pytest.approx([0, 0, -3])
    mirror = Box("mirror", (0, 1.2, -4.02), (0.04, 2.4, 2), 0, np.pi / 2)
    flush = Detection("person", 0.46, 0.27, 0.54, 0.7)
    assert mount.place(flush, [floor, mirror]) is None
    assert mount.place(in_front, [floor, mirror]) is not None
    assert mount.place(Detection("pet", 0.48, 0.3, 0.52, 0.52), [floor, mirror]) is not None


def test_crossing_depth_jump_does_not_spawn_a_third_track():
    tracks = Tracks()

    def observe(stamp, *xz):
        tracks.step(stamp, "fixture", [("person", np.array([x, 0.0, z])) for x, z in xz])
        return [t.key for t in tracks.active]

    first = observe(0, (0.21, -0.94), (-0.09, -0.15))
    # Partly hidden feet temporarily put the far person farther back.
    assert observe(500, (-0.24, -1.82), (0.09, -0.15)) == first
    assert observe(1000, (-0.28, -0.94), (0.29, -0.15)) == first
    # A second box at nearly the same foot point cannot start an extra figure.
    assert observe(1500, (-0.47, -0.94), (0.49, -0.15), (-0.52, -0.9)) == first
    # Two existing figures may still cross closely without merging.
    assert observe(2000, (-0.03, -0.46), (0.06, -0.44)) == first
    assert all(not t.missed for t in tracks.active)
