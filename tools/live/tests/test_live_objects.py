from math import cos, pi, sin
from unittest.mock import AsyncMock, MagicMock, Mock

import numpy as np
import pytest

from change.__main__ import Receiver
from change.floor_pose import Projection, local_parts, wrap, yaw
from change.objects import Objects, eligible
from change.people import People
from change.worker import Writer
from movers.detector import Detection
from movers.single import Mount
from sim.moved import trial


def source(case):
    return {"id": "fixed", "kind": "tapo", "bridge": True, "calibration": case.calibration}


@pytest.mark.parametrize("index", [0, 1, 2])
async def test_clear_only_single_camera_and_loss(monkeypatch, index):
    case = trial(811, index)
    case.model["movable"] = None
    people = People(Mock(return_value=[]))
    tracker = Objects((1, 1), [case.model])
    people.objects = tracker
    sensor = source(case)
    tracker.calibrate([sensor])
    receiver = Receiver(people)
    receiver.calibrate([sensor])
    moves = []
    for i in range(16):
        stamp = 10000 + 500 * i
        if i == 4:
            people.detector = Mock(return_value=[Detection("person", 0.4, 0.1, 0.6, 0.8)])
        if i == 7:
            people.detector = Mock(return_value=[])
        monkeypatch.setattr("change.people.ms", lambda t=stamp: t)
        receiver.receive("fixed", case.before if i < 4 else case.after, stamp)
        await people.tick(case.surfaces)
        ops = tracker.batch(stamp, case.surfaces)
        if ops:
            assert i >= 9
            moves.append(ops)
            tracker.committed(ops, [{"version": 2}, {"version": 3}])
    assert len(moves) == 1
    write, event = moves[0]
    assert event["event"]["payload"]["state"] == "moved"
    item = write["element"]
    assert np.linalg.norm(np.subtract(case.truth[:3], item["pose"][:3])) <= 0.0508
    assert abs(wrap(yaw(case.truth) - yaw(item["pose"]))) < 0.1
    assert write["expectedVersion"] == 0 and "offset" not in item
    tracker.calibrate([])
    held = tracker.batch(20000, case.surfaces)[0]
    assert held["expectedVersion"] == 2
    assert held["element"]["pose"] == item["pose"]
    assert held["element"]["livePose"]["state"] == "unsure"
    assert held["element"]["livePose"]["lastSeen"] == item["livePose"]["lastSeen"]


def test_near_square_quarter_turn_revision_and_symmetric_ambiguity():
    case = trial(811, 0)
    obj = case.model
    for change in (
        {"movable": False},
        {"hidden": True},
        {"hinge": "left"},
        {"layer": "agent/shell"},
    ):
        assert not eligible({**obj, **change})
    mount = Mount.read(case.calibration)
    box = obj["box"]
    x, _, z = box["center"]
    a = yaw(box["center"] + box["rotation"])
    original = Projection(mount, case.before.shape, obj).mask(np.array([x, z, a]))
    box["rotation"] = [0, sin((a + pi / 2) / 2), 0, cos((a + pi / 2) / 2)]
    box["size"].reverse()
    obj["version"] += 1
    flip = Projection(mount, case.before.shape, obj)
    assert np.array_equal(original, flip.mask(np.array([x, z, a + pi / 2])))
    assert local_parts(obj).shape == (48, 3)
    prior = {"id": "live-object:seat_0", "livePose": {"key": "seat_0", "elementVersion": 1}}
    assert not Objects((2, 1), [prior, obj]).live
    obj["parts"] = [obj["parts"][0]]
    square = Projection(mount, case.before.shape, obj)
    assert square.match(square.mask(np.array([x, z, a]))) is None


async def test_grants_and_rebuilds_flush_frames(monkeypatch):
    case = trial(811, 1)
    writer = Writer("fixture")
    http = MagicMock()
    response = http.request.return_value.__aenter__.return_value
    response.raise_for_status = Mock()
    response.json = AsyncMock(return_value=[source(case)])
    response.headers = {
        "X-Live-Moved": "on",
        "X-Live-Moved-Model": "1",
        "X-Live-Moved-Consent": "1",
    }
    receiver = Receiver()
    try:
        with monkeypatch.context() as patch:
            patch.setattr(writer, "http", http)
            patch.setattr(writer, "request", AsyncMock(return_value=[case.model]))
            await receiver.refresh(writer)
            assert not receiver.people
            response.headers["X-Live-People"] = "on"
            await receiver.refresh(writer)
            old = receiver.people.objects
            assert old.objects
            response.headers["X-Live-Moved-Model"] = "2"
            await receiver.refresh(writer)
            assert receiver.people.objects is not old
            del response.headers["X-Live-Moved"]
            await receiver.refresh(writer)
            assert receiver.people.objects is None
    finally:
        await writer.close()


def test_stationary_blurred_silhouette_does_not_move_with_one_pixel_camera_shake():
    import cv2

    from change.floor_pose import solve
    from sim.moved_day import DAY_SEED, Room

    room = Room(DAY_SEED, 0, "static")
    item = room.items[0]

    def shifted(d):
        image = cv2.warpAffine(
            room.before,
            np.array([[1.0, 0, d], [0, 1.0, d]]),
            (640, 360),
            borderMode=cv2.BORDER_REPLICATE,
        )
        return cv2.GaussianBlur(image, (5, 5), 1)

    fit = solve(
        item.model,
        item.start,
        Mount.read(room.case.calibration),
        room.case.surfaces,
        shifted(-1),
        shifted(1),
    )
    assert fit is None or fit.pose == item.start


@pytest.mark.parametrize("index", [2, 3, 14, 15])
def test_monochrome_move_needs_a_real_signed_exchange(index):
    from change.floor_pose import solve
    from sim.moved_stream import SCENARIOS, Room, Stream
    from sim.moved_stress import MOVE_SEED

    room = Room(MOVE_SEED, index, SCENARIOS[index])
    stream = Stream(MOVE_SEED + 3000 + index)
    before = stream.sample(room.before, -7, True)
    after = stream.sample(room.after, 10, True)
    obj = room.items[0]

    def fit(image):
        return solve(
            obj.model,
            obj.start,
            Mount.read(room.case.calibration),
            room.case.surfaces,
            before,
            image,
        )

    static = fit(stream.sample(room.before, 11, True))
    assert not static or static.pose == obj.start
    result = fit(after)
    if index == 3:
        # A backrest merges with the wall. This is a miss in the move score.
        assert result is None
        return
    assert result and np.linalg.norm(np.subtract(result.pose[:3], obj.end[:3])) <= 0.0508
    assert abs(wrap(yaw(result.pose) - yaw(obj.end))) < 0.1


async def test_low_contrast_motion_wakes_object_tracking(monkeypatch):
    from sim.moved_stream import Room, Stream
    from sim.moved_stress import MOVE_SEED

    room = Room(MOVE_SEED, 14, "ir")
    stream = Stream(MOVE_SEED + 3014)
    frames = [stream.sample(room.draw(t), t, True) for t in [-7, -5, -3, 10, 12, 14]]
    detector = Mock(return_value=[])
    people = People(detector)
    roster = [source(room.case)]
    objects = Objects((1, 1), [room.case.model])
    objects.calibrate(roster)
    people.objects = objects
    people.calibrate(roster)
    reports = []
    for i, frame in enumerate(frames):
        stamp = 10000 + 500 * i
        monkeypatch.setattr("change.people.ms", lambda t=stamp: t)
        people.offer("fixed", stamp, frame, None, None)
        await people.tick(room.case.surfaces)
        reports.extend(objects.batch(stamp, room.case.surfaces))
    assert reports and reports[0]["element"]["livePose"]["state"] == "moved"
    assert len(set(reports[0]["element"]["evidenceRefs"])) == 3


async def test_quiet_baseline_costs_one_pass_but_an_arrival_still_needs_two():
    from sim.moved_holdout import Replay

    case = trial(811, 2)
    detector = Mock(return_value=[])
    replay = Replay(case, detector)
    for i in range(5):
        assert not await replay.feed(10000 + 500 * i, case.before)
    assert detector.call_count == 1
    assert not await replay.feed(12500, case.after)
    assert not await replay.feed(13000, case.after)
    assert detector.call_count == 2
    reports = await replay.feed(13500, case.after)
    assert reports[0]["element"]["livePose"]["state"] == "moved"
    assert len(set(reports[0]["element"]["evidenceRefs"])) == 3


def test_duplicate_arriving_cannot_move_a_still_visible_original():
    from change.floor_pose import solve
    from sim.moved_stream import Room
    from sim.moved_stress import DEV_SEED

    room = Room(DEV_SEED, 2, "square")
    item = room.items[0]
    image = room.after.copy()
    # Keep the source visible when a same-colour object arrives elsewhere.
    mount = Mount.read(room.case.calibration)
    view = Projection(mount, room.before.shape, item.model)
    p = item.start
    mask = view.mask(np.array([p[0], p[2], yaw(p)]))
    image[mask > 0] = room.before[mask > 0]
    fit = solve(item.model, p, mount, room.case.surfaces, room.before, image)
    assert not fit or fit.pose == p
