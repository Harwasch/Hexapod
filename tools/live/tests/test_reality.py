from dataclasses import replace

import numpy as np
import pytest

from change.geometry import Box, render
from change.tiles import ChangeSignal, Tile, Tiles
from change.view import Frame, Renderer
from change.worker import Reality, delta, instant
from movers.track import Tracker
from physics.motion import Motion, Shell
from sim.reality import CAMERAS, HEIGHT, baseline, capture, truth

IDS = ["west", "east", "phone"]


def test_pet_motion_inside_furniture_is_not_a_second_pet() -> None:
    # Both cameras agree on two shifting silhouettes. Only the left one has
    # free ground beneath it. The right one is residual error at a rebuilt seat.
    floor = next(t for t in baseline() if t.name == "floor")
    tiles = Tiles([floor])
    renderer = Renderer(tiles)
    room = Shell(tiles.shell.bounds, [np.array([0.3, -1.1, 1.3, -0.1])])
    tracker, unobstructed = Tracker(), Tracker()
    for ms, shift in [(0, -0.1), (200, 0.1)]:
        patches = [
            Box("patch", (x + shift, 0.2, -0.6), (0.6, 0.4, 0.4), 0xF4C482) for x in (-0.8, 0.8)
        ]
        views = []
        for i, camera in enumerate(CAMERAS[:2]):
            rgb, _ = render([*tiles.boxes, *patches], camera.pose, HEIGHT)
            views.append(renderer.compare(Frame(IDS[i], ms, camera, rgb)))
        tracks = tracker.step(views, ms, room)
        both = unobstructed.step(views, ms, tiles.shell)
    assert [t.kind for t in both] == ["pet", "pet"]
    assert [t.kind for t in tracks] == ["pet"]
    assert tracks[0].origin[0] < 0


def test_replay_and_held_out_prediction() -> None:
    # Process 5 Hz, withhold the intervening 100 ms samples from the filter.
    signals: list[ChangeSignal] = []
    tiles = Tiles([Tile.read(t.element([])) for t in sorted(baseline(), key=lambda t: t.key)])
    before = tiles.active.copy()
    world = Reality(tiles, signals.append)
    seen: dict[str, set[str]] = {"person": set(), "pet": set()}
    observed = []
    predicted = []
    held = []
    entered: list[str] = []
    for ms in range(0, 10800, 200):
        ops = world.step(ms, capture(ms / 1000, ms, IDS))
        entered.extend(
            o["event"]["payload"]["label"]
            for o in ops
            if o.get("event", {}).get("kind") == "entered"
        )
        live = [op["element"] for op in ops if op.get("element", {}).get("layer") == "live"]
        extrapolated = world.step(ms + 100, [])
        for e in live:
            seen[e["class"]].add(e["id"])
            actual = truth(ms / 1000)
            future = truth((ms + 100) / 1000)
            if e["class"] == "person" and actual and future and e["provenance"] == "observed":
                pos = np.array(e["pose"][:3])
                observed.append(np.linalg.norm(pos - actual))
                ahead = next(op["element"] for op in extrapolated if op["element"]["id"] == e["id"])
                assert ahead["provenance"] == "predicted"
                predicted.append(np.linalg.norm(np.array(ahead["pose"][:3]) - future))
                held.append(np.linalg.norm(pos - future))
    assert entered == ["person", "pet"]
    assert all(len(ids) == 1 for ids in seen.values()) and not world.visible
    assert observed[0] < 0.15  # clipped entrance with depth
    assert len(observed) > 25 and np.percentile(observed, 95) < 0.15
    for name, values in [("observed", observed), ("predicted", predicted), ("last", held)]:
        print(name, len(values), np.percentile(values, [50, 95]))
    assert np.mean(predicted) < np.mean(held)
    assert [s.kind for s in signals] == ["moved"]
    signal = signals[0]
    assert signal.before is before["chair"] and signal.after is tiles.active["chair"]
    assert len(signal.affected) == 2
    assert all(tile is tiles.active[k] for k, tile in before.items() if k != "chair")
    assert (
        np.linalg.norm(np.array(tiles.active["chair"].parts[0].center) - [1.95, 0.47, -1.01]) < 0.15
    )


@pytest.mark.parametrize(
    ("scenario", "expected"),
    [
        ("addition", ["added"]),
        ("removal", ["removed"]),
        ("reviewed", []),
        ("lighting", []),
        ("one", []),
        ("transient", []),
        ("occlusion", []),
    ],
)
def test_independent_persistent_votes(scenario: str, expected: list[str]) -> None:
    priors = baseline()
    if scenario == "reviewed":
        priors = [replace(t, key="agent:model:chair") if t.name == "chair" else t for t in priors]
    tiles = Tiles(priors)
    signals: list[ChangeSignal] = []
    world = Reality(tiles, signals.append)
    boxes = list(tiles.boxes)
    if scenario == "addition":
        boxes.append(Box("crate", (0, 0.45, 0), (0.7, 0.9, 0.6), 0x118A56))
    if scenario in {"removal", "reviewed"}:
        boxes = [b for b in boxes if b.name != "chair"]
    frames = []
    for i, camera in enumerate(CAMERAS):
        rgb, mm = render(boxes, camera.pose, HEIGHT)
        if scenario == "lighting":
            rgb = np.clip(rgb.astype(int) + 45, 0, 255).astype(np.uint8)
        if scenario == "one" and i == 1:
            rgb[:] = 0
        frames.append(Frame(IDS[i], 0, camera, rgb, mm if i == 2 else None))
    for ms in range(0, 2000, 200):
        batch = [replace(f, ms=ms) for f in frames]
        if scenario == "transient" and ms == 200:
            batch = capture(5, ms, IDS)
        if scenario == "occlusion":
            batch = capture(1.8, ms, IDS)
        world.step(ms, batch)
    assert [s.kind for s in signals] == expected


def test_swept_collision_and_correction() -> None:
    room = Shell(np.array([-3, -3, 3, 3]), [np.array([1, -1, 1.1, 1])])
    motion = Motion(np.zeros(2), 0)
    motion.mean[2] = 5
    assert motion.predict(1000, room, 0.2).tolist() == pytest.approx([0.8, 0])
    motion.mean[2] = -5
    assert motion.predict(1000, room, 0.2).tolist() == pytest.approx([-2.8, 0])
    motion.observe(np.array([0, 1]), 1000, room, 0.2)
    assert motion.mean[1] > 0.9


def test_delta_uses_commit_and_sensor_clocks() -> None:
    rev = {"version": 3, "createdAt": instant(2000), "effectiveAt": instant(1200)}
    d = delta({"op": "upsert", "element": {"id": "one"}}, rev)
    assert d["ms"] == 2000 and d["element"]["createdAt"] == instant(1200)


def test_room_frame_alignment() -> None:
    from change.__main__ import Receiver
    from protocol import Packet

    receiver = Receiver()
    frame = capture(0, 0, IDS)[2]
    receiver.calibrate(
        [
            {
                "id": "phone",
                "calibration": {
                    "pose": frame.camera.pose,
                    "quality": 1,
                    "intrinsics": np.array(frame.camera.intrinsics) * 2,
                },
            }
        ]
    )
    receiver.clocks["phone"] = (10, 1000)
    receiver.times["phone"] = 2400
    receiver.depths["phone"] = Packet("depth", 2390, indices=(23, 45), width=2, height=1)
    receiver.receive("phone", np.zeros_like(frame.rgb), 1450)
    assert not receiver.pending
    receiver.receive("phone", frame.rgb, 1450)
    received = receiver.pending.pop("phone")
    assert received.ms == 1400 and received.camera == frame.camera
    assert received.depth is not None and received.depth.tolist() == [[23, 45]]
    receiver.receive("phone", frame.rgb, 1460)
    assert not receiver.pending
    receiver.times["phone"] = 2450
    receiver.receive("phone", frame.rgb, 2450)
    assert not receiver.pending


def test_rigid_rebuild_keeps_unrelated_gaussians():
    import gzip

    from buildup.geometry import Cloud, splat_tiles
    from change.rebuild import moved_preview

    chair = next(t for t in baseline() if t.name == "chair")
    delta = np.array([0.5, 0, -1.5])
    moved = chair.translate(delta)
    cloud = Cloud(
        np.array([chair.parts[0].center, [-1, 1, -2]]),
        np.ones((2, 3)) * 0.5,
        np.ones((2, 3)) * 0.03,
        np.ones(2) * 0.75,
    )
    old = cloud.spz()
    result = moved_preview(old, chair, moved)
    assert result
    new, bounds = result
    assert bounds[0] == -1
    assert gzip.decompress(new)[25:] == gzip.decompress(old)[25:]
    assert splat_tiles.unpack_spz(new)["x"][0] - splat_tiles.unpack_spz(old)["x"][0] == 0.5
