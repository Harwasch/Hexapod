import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from agent.build import build
from agent.check import check, render
from agent.geometry import Frame, fit
from agent.refine import Observation, Track, learn
from agent.shell import extract
from agent.spot import Library, Spot
from agent.vision import Anthropic, Local, backend
from sim.room import BASE, FIXED, Box, path
from sim.room import render as photo


def view(boxes, pose, stamp="0"):
    return Frame(stamp, pose, (460.8, 460.8, 320.0, 180.0), *photo(boxes, pose, 360), True)


def packets(boxes):
    return [b.mesh(i, 0, "add") for i, b in enumerate(boxes)]


def test_shell_void_and_slope():
    room = [BASE[0], replace(BASE[0], center=(0, 3, 0))]
    for x in (-2, 2):
        room.append(Box("wall", (x, 1.5, -2), (3, 3, 0.04), 0))
    room.append(Box("lintel", (0, 2.65, -2), (1, 0.7, 0.04), 0))
    shell = extract(packets(room), [])
    assert {s.name for s in shell} == {"floor", "ceiling", "opening", "wall"}
    gap = next(s for s in shell if s.name == "opening")
    assert abs(gap.part.center[0]) < 0.25
    assert not any(
        s.name == "wall" and abs(s.part.center[0]) < s.part.size[0] / 2 and s.part.center[1] < 2
        for s in shell
    )
    field = packets([BASE[0], Box("strip", (0, 0.01, 0), (5, 0.02, 1), 0)])
    assert {p.name for p in extract(field, [], True)} == {"ground", "path"}
    vertices = np.reshape(field[0].values, (-1, 3)).copy()
    vertices[:, 1] += 0.25 * vertices[:, 0]
    field[0].values = tuple(vertices.flat)
    assert extract(field[:1], [], True)[0].name == "slope"


def test_depth_only_and_missing_depth():
    f = Frame(
        "id",
        (0, 2, 0, -(2**-0.5), 0, 0, 2**-0.5),
        (50, 50, 40, 30),
        np.zeros((60, 80, 3), np.uint8),
        np.full((60, 80), 3000),
    )
    f.depth[:4] = 0
    surface = extract([], [f])[0]
    assert surface.name == "floor"
    assert np.isclose(surface.part.center[1], -1)
    assert extract([], []) == []


def test_identity_and_ambiguous_twins():
    body = fit(BASE[10].vertices(), 0xFF1133)
    s = Spot("chair", body, [body], [0.8, 0.2, 0.1])
    lib = Library()
    assert lib.match(s, set()).status == "new class"
    lib.classes[s.name] = learn(s)
    assert lib.match(s, set()).status == "new instance"
    row = {**body.data(), "className": "chair", "id": "west", "appearance": s.appearance}
    lib.instances["west"] = row
    assert lib.match(s, set()).status == "known"
    body.center[0] += 2
    moved = lib.match(s, set())
    assert moved.status == "changed" and moved.prior["id"] == "west"
    assert lib.match(s, {"west"}).status == "new instance"
    assert lib.match(replace(s, appearance=[0, 1, 0]), set()).status == "new instance"
    lib.instances["east"] = {**row, "id": "east"}
    assert lib.match(s, set()).status == "unsure"


def test_independent_property_updates():
    b = fit(BASE[10].vertices(), 0)
    person = Spot("person", b, [b], [0, 0, 0])
    track = Track()
    ticks = [track.update(person, Observation(t, "v1"), []) for t in range(1000)]
    assert sum("joints" in step for step in ticks) == 30
    assert sum("pose" in step for step in ticks) == 10
    assert sum("clothing" in step for step in ticks) == 1
    step = track.update(
        person, Observation(1000, "v1", "walk", event="push", mass_kg=72, friction=0.4), []
    )
    assert {"clothing", "physics"} <= step and "shape" not in step
    assert track.properties["physics"]["massKg"] == 72
    step = track.update(person, Observation(1100, "v2", "walk", close=True, event="push"), [])
    assert {"detail", "shape"} <= step and "clothing" not in step and "physics" not in step
    chair = replace(person, name="chair")
    assert "shape" not in track.update(chair, Observation(1200, "v3"), [])
    assert "shape" in track.update(chair, Observation(1300, "v3", changed=True), [])


async def test_vision_boundary(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert isinstance(backend(), Local)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fixture")
    assert isinstance(backend(local=True), Local)

    async def recorded(self, body):
        assert body["model"] == "claude-opus-5-5"
        assert body["messages"][0]["content"][1]["source"]["media_type"] == "image/jpeg"
        return json.loads(Path("tests/fixtures/agent-vision.json").read_text())

    monkeypatch.setattr(Anthropic, "request", recorded)
    hints = await backend().spot(
        [view(BASE, FIXED[0])], [{"id": "west", "color": 1, "className": "chair"}]
    )
    assert hints[0][0].xy == (320.0, 90.0) and hints[0][0].instance == "west"


def test_holdout_is_read_only_and_rejects_regression():
    f = view(BASE, path(0))
    source = f.image.copy()
    obj = fit(BASE[5].vertices(), BASE[5].color)
    for primitive in ("box", "capsule", "cylinder"):
        assert render([replace(obj, primitive=primitive)], f)[1].any()
    verdict = check([obj], [replace(obj, color=0xFF00FF)], [f])
    assert verdict.after < verdict.before and not verdict.accepted
    assert verdict.kept == verdict.before and np.array_equal(source, f.image)
    assert not check([obj], [obj], []).accepted


async def test_build_and_resume_after_move():
    library = Library()
    writes = []

    async def save(path, data):
        writes.append((path, data))

    for turn in range(2):
        boxes = [
            replace(b, center=tuple(np.add(b.center, [0.5, 0, 0])))
            if b.name == "chair" and turn
            else b
            for b in BASE
        ]
        train = [view(boxes, p, str(i)) for i, p in enumerate(FIXED)]
        held = [view(boxes, path(t), f"phone:{t}") for t in (0, 4)]
        if turn == 0:
            with pytest.raises(ValueError):
                await build([], train, train, library, Local(), save, Observation(0, "v0"))
        results = await build(
            packets(boxes),
            train,
            held,
            library,
            Local(),
            save,
            Observation(turn * 1000, "v" + str(turn)),
        )
        assert all(r.kept >= r.before for r in results)
        (chair,) = [i for i in library.instances.values() if i["className"] == "chair"]
        assert chair["version"] == turn + 1
        if turn == 0:
            first = chair["id"]
            stages = [data["element"]["layer"] for _, data in writes if "element" in data]
            assert stages == sorted(stages, key=["agent/shell", "agent/big", "agent/small"].index)
            assert len(set(stages)) == 3
        else:
            assert chair["id"] == first and chair["match"] == "changed"
        library = Library.load(
            json.loads(
                json.dumps(
                    {
                        "classes": list(library.classes.values()),
                        "instances": list(library.instances.values()),
                    }
                )
            )
        )


def test_sensor_cadence_does_not_mutate_the_accepted_version():
    from agent.motion import Motion, physics
    from agent.spot import spot

    box = Box("person", (0, 0.9, 0), (0.48, 1.8, 0.3), 0x123456)
    packet = box.mesh(7, 0, "add")
    (obj,) = spot([packet], [], [], [])
    assert obj.stage == "movers"
    record = {
        "id": "person",
        "version": 2,
        "properties": {},
        "parts": [p.data() for p in obj.parts],
    }
    motion = Motion()
    motion.bind({id(packet): ("phone", 7)}, obj, record, "visit")
    motion.observe(("other", 7), packet, 100)
    assert not motion.proposal("person", 2).properties
    poses = set()
    skeletons = set()
    for t in range(0, 1000, 10):
        frame = replace(box, center=(t / 1000, 0.9, 0))
        motion.observe(("phone", 7), frame.mesh(7, t, "update"), t)
        props = motion.proposal("person", 2).properties
        poses.add(props["poseAt"])
        skeletons.add(props["skeletonAt"])
    assert len(poses) == 10 and len(skeletons) == 30
    joints = np.reshape(props["joints"], (-1, 3))
    assert joints.shape == (len(learn(obj)["articulation"]), 3)
    assert joints[0, 1] > joints[1, 1] > joints[2, 1] > joints[4, 1] > joints[5, 1]
    assert motion.proposal("person", 3) is None
    assert record["properties"] == {} and record["parts"][0]["pose"][0] == 0
    events = [
        {"kind": "physics", "id": "lift", "elementRefs": ["agent:chair"], "payload": {"massKg": 7}}
    ]
    obs = Observation(1000, "visit")
    assert physics(events, "chair", obs).mass_kg == 7
    assert physics(events, "person", obs).event == ""


def test_connected_floor_is_removed_before_grouping():
    from agent.geometry import Part
    from agent.shell import Surface
    from agent.spot import segments
    from protocol import Packet

    floor = Part(np.zeros(3), np.array([4, 0.025, 4]), np.eye(3), 0)
    # One LiDAR anchor spans the floor and a vertical panel sharing an edge.
    packet = Packet(
        "add",
        0,
        (-2, 0, -2, 2, 0, -2, 2, 0, 2, -2, 0, 2, 0, 0, 0, 0, 0, 0.4, 0, 0.6, 0, 0, 0.6, 0.4),
        indices=(0, 1, 4, 1, 2, 4, 2, 5, 4, 2, 3, 5, 3, 0, 4, 3, 4, 5, 4, 5, 6, 5, 6, 7),
    )
    groups = segments([packet], [Surface("floor", floor, 100)])
    assert len(groups) == 1 and len(groups[0]) == 1
    assert np.allclose(groups[0][0].center, [0, 0.3, 0.2])


def test_cross_camera_new_detection_outside_mesh():
    from agent.spot import spot
    from agent.vision import Detection

    target = Box("case", (0, 1, -1), (0.4, 0.4, 0.35), 0xDD3311)
    train = [view([*BASE[:5], target], pose, str(i)) for i, pose in enumerate(FIXED)]
    hints = [[Detection("case", tuple(f.project(np.array(target.center))[0]), 0.9)] for f in train]
    assert not spot([], [], train[:1], hints[:1])
    (obj,) = spot([], [], train, hints)
    assert obj.name == "case" and np.allclose(obj.body.center, target.center)
    assert obj.body.color != 0 and obj.body.size.min() > 0
    assert len(spot(packets([target]), [], train, hints)) == 1


def test_continuous_slow_move_refreshes_clothing_once():
    from agent.motion import Motion
    from agent.spot import spot

    person = Box("person", (0, 0.9, 0), (0.45, 1.8, 0.25), 0xAB3311)
    packet = person.mesh(1, 0, "add")
    (obj,) = spot([packet], [], [], [])
    motion = Motion()
    motion.bind(
        {id(packet): ("phone", 1)},
        obj,
        {
            "id": "walk",
            "version": 1,
            "properties": {"move": ""},
            "parts": [p.data() for p in obj.parts],
        },
        "visit",
    )
    moves = set()
    for tick in range(1, 31):
        moved = replace(person, center=(tick * 0.02, 0.9, 0))
        motion.observe(("phone", 1), moved.mesh(1, tick, "update"), tick * 33)
        moves.add(motion.proposal("walk", 1).properties["move"])
    assert len(moves - {""}) == 1


async def test_rejected_update_leaves_durable_instance_and_scene_untouched():
    # Same geometry, erroneous new colour. The old part still fits the photo.
    boxes = BASE[:5] + [Box("case", (0, 0.4, 0), (0.6, 0.8, 0.5), 0x444444)]
    train = [view(boxes, FIXED[0], "fit")]
    held = [view(boxes, path(0), "held")]
    part = fit(boxes[-1].vertices(), boxes[-1].color)
    obj = Spot("box", part, [part], [0.27] * 3)
    prior = {
        **part.data(),
        "className": "box",
        "version": 1,
        "id": "old",
        "appearance": obj.appearance,
        "properties": {},
        "parts": [part.data()],
    }
    library = Library({"box": learn(obj)}, {"old": prior})
    writes = []

    async def save(route, data):
        writes.append((route, data))

    altered = [*boxes[:-1], replace(boxes[-1], color=0x5F5F5F)]
    checks = await build(
        packets(altered), train, held, library, Local(), save, Observation(42, "v2", changed=True)
    )
    assert len(checks) == 1 and checks[0].after < checks[0].before
    assert library.instances == {"old": prior}
    assert all(
        route == "/versions" and data["element"]["layer"] == "agent/shell" for route, data in writes
    )


def test_seat_and_back_across_a_scan_gap():
    from agent.geometry import Part
    from agent.spatial import assemble
    from agent.spot import label

    seat = Part(np.array([0.0, 0.48, 0.0]), np.array([0.88, 0.14, 0.66]), np.eye(3), 0)
    back = Part(np.array([0.0, 0.91, -0.46]), np.array([0.82, 0.58, 0.12]), np.eye(3), 0)
    (parts,) = assemble([[seat], [back]])
    body = fit(np.concatenate([p.vertices for p in parts]), 0)
    assert label(body, parts) == "chair"


def test_static_silhouette_is_not_a_person_without_a_detection(monkeypatch):
    from agent import spot
    from agent.geometry import Part

    upright = Part(np.zeros(3), np.array([0.46, 1.7, 0.22]), np.eye(3), 0)
    monkeypatch.setattr(spot, "spatial", lambda *_: [[upright]])
    mesh = packets([Box("panel", (0, 1, 0), (0.46, 1.7, 0.22), 0)])
    (candidate,) = spot.spot(mesh, [], [], [])
    assert candidate.stage != "movers"


def test_local_votes_bridge_codec_seams():
    from agent.vision import locate

    obj = Box("panel", (0.0, 1.0, 0.0), (0.4, 0.4, 0.4), 0xEF6048)
    views = [view([obj], pose) for pose in FIXED]
    for f in views:
        x = round(f.project(np.asarray(obj.center))[0][0])
        f.image[:, x - 1 : x + 1] = 0
    votes = Local().regions(views, [{"className": obj.name, "color": obj.color}])
    assert all(len(v) == 1 for v in votes)
    assert "panel" in locate(views, votes)


def test_revisit_keeps_shell_id_across_partial_sweeps():
    from agent.build import shell_key

    wall = fit(BASE[1].vertices(), BASE[1].color)
    previous = [{"class": "wall", "bounds": wall.bounds, "id": "agent:shell:7"}]
    assert shell_key("wall", wall, previous, set(), 0) == "agent:shell:7"
    assert shell_key("opening", wall, previous, set(), 7) == "agent:shell:8"


async def test_move_forgets_parked_phone_while_keeping_the_other_sensors():
    from types import SimpleNamespace

    from agent.room import Room

    room = Room("http://localhost")
    room.refresh([{"id": "stays"}, {"id": "moves"}])
    mesh = packets(BASE[:1])[0]
    for sensor in ("stays", "moves"):
        room.mesh[sensor, 4] = mesh
        room.frames[sensor].append(view(BASE, FIXED[0]))
    room.refresh([{"id": "stays"}])
    # Its original RTC identity may remain connected in Observe.
    room.receive(
        SimpleNamespace(
            participant=SimpleNamespace(identity="sensor:moves"), topic="mesh", data=mesh.encode()
        )
    )
    assert list(room.frames) == ["stays"] and list(room.mesh) == [("stays", 4)]
