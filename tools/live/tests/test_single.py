import numpy as np
import pytest

from change.geometry import Box
from movers.detector import Detection
from movers.single import Mount, Tracks, Trigger


def test_exposure_noise_and_slow_motion():
    gate = Trigger()
    rng = np.random.default_rng(91)
    room = rng.integers(30, 150, (180, 320, 3), dtype=np.uint8)
    for _ in range(3):
        assert gate.wake(room)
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
        return [t.element(ms) for t in tracks.active]

    a, b = step(0, -0.8, 0.8)
    step(400, -0.4, 0.4)
    predicted, other = step(800)
    assert predicted["provenance"] == "predicted" and predicted["evidenceRefs"] == ["cam:400"]
    assert -0.4 < predicted["pose"][0] < other["pose"][0]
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
