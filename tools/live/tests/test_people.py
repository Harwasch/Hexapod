import json
from unittest.mock import Mock

import numpy as np
import pytest

from change.__main__ import Receiver
from change.geometry import Box
from change.people import People
from change.worker import delta, instant
from movers.detector import Detection

FLOOR = [Box("floor", (0, -0.05, -3), (8, 0.1, 6), 0)]
IMAGE = np.arange(128, dtype=np.uint8).reshape(8, 16, 1).repeat(3, axis=2)
PERSON = Detection("person", 0.4, 0.15, 0.6, 0.9)


def sensor(sid, kind="tapo", status="registered"):
    return {
        "id": sid,
        "kind": kind,
        "bridge": kind == "tapo",
        "calibration": {
            "pose": [0, 1.5, 0, 0, 0, 0, 1],
            "intrinsics": [320, 320, 319.5, 179.5],
            "resolution": [640, 360],
            "quality": 1.0,
            "registration": status,
        },
    }


@pytest.mark.parametrize("kind", ["browser", "tapo"])
async def test_only_registered_fixed_latest_reaches_v14(monkeypatch, kind):
    now = 2000
    monkeypatch.setattr("change.people.ms", lambda: now)
    detector = Mock(return_value=[PERSON])
    people = People(detector)
    r = Receiver(people)
    r.calibrate([sensor("a", kind, "drift")])
    r.receive("a", IMAGE, now - 5)
    assert not await people.tick(FLOOR)
    r.calibrate([sensor("a", kind)])
    if kind == "browser":
        r.receive("a", IMAGE, now - 3)
        assert not await people.tick(FLOOR)
        packet = Mock(topic="budget", data=b'{"fixed":true}')
        packet.participant.identity = "sensor:a"
        r.data(packet)
    r.receive("a", IMAGE, now - 1)
    r.receive("a", IMAGE[::-1], now)
    assert not r.pending
    op, entered = await people.tick(FLOOR)
    assert people.watches["a"].latest is None
    assert detector.call_count == 1 and np.array_equal(detector.call_args.args[0], IMAGE[::-1])
    assert entered["event"]["kind"] == "entered"
    wire = delta(op, {"version": 2, "createdAt": instant(now), "effectiveAt": op["effectiveAt"]})
    element = json.loads(json.dumps(wire))["element"]
    assert element["class"] == "person" and element["layer"] == "live"
    assert element["evidenceRefs"] == ["a:2000"]
    assert entered["event"]["elementRefs"] == [element["id"]]
    assert len(element["pose"]) == 7 and len(element["bounds"]) == 6
    assert element["createdAt"] == instant(now)
    for _ in range(10):
        now += 500
        r.receive("a", IMAGE[::-1], now)
        await people.tick(FLOOR)
    assert detector.call_count == 3
    r.calibrate([sensor("a", kind, "lost")])
    remove, lost = await people.tick(FLOOR)
    assert remove["id"] == element["id"] and lost["event"]["kind"] == "lost"
    assert not await people.tick(FLOOR)


async def test_budget_fairness_stale_cleanup_and_failure(monkeypatch):
    now = 1000
    monkeypatch.setattr("change.people.ms", lambda: now)
    detector = Mock(return_value=[PERSON])
    people = People(detector)
    r = Receiver(people)
    r.calibrate([sensor(i) for i in "abc"])
    for i in "abc":
        r.receive(i, IMAGE, now)
    people.credit = -1
    assert not await people.tick(FLOOR)
    people.credit = 5
    for i in "abc":
        op, _ = await people.tick(FLOOR)
        assert op["element"]["evidenceRefs"] == [f"{i}:1000"]
    now += 4000
    assert len(await people.tick(FLOOR)) == 6
    assert not people.watches
    r.calibrate([sensor("a")])
    r.receive("a", IMAGE, now)
    detector.side_effect = ValueError()
    assert not await people.tick(FLOOR)
    assert people.retry_at > now and not people.watches


async def test_late_result_cannot_revive_retired_camera(monkeypatch):
    monkeypatch.setattr("change.people.ms", lambda: 10)
    people = People()
    r = Receiver(people)
    r.calibrate([sensor("a")])
    r.receive("a", IMAGE, 10)

    async def retire(*args):
        r.leave(Mock(identity="sensor:a"))
        return [PERSON]

    monkeypatch.setattr("change.people.asyncio.to_thread", retire)
    assert not await people.tick(FLOOR)


async def test_expire_only_second_of_two_people(monkeypatch):
    from movers.single import Target

    monkeypatch.setattr("change.people.ms", lambda: 2500)
    people = People()
    people.calibrate([sensor("a")])
    first = Target("person", np.zeros(3), 2000, "a:2000")
    second = Target("person", np.ones(3), 500, "a:500", missed=True)
    watch = people.watches["a"]
    watch.tracks.active = [first, second]
    remove, _ = await people.tick(FLOOR)
    assert remove["id"] == second.key and watch.tracks.active == [first]


def test_opt_in_does_not_replace_non_bridge_furniture_votes():
    people = People()
    r = Receiver(people)
    r.calibrate([{**sensor("old"), "bridge": False}, sensor("new")])
    assert set(r.cameras) == {"old"}
    assert set(people.watches) == {"new"}


async def test_model_start_never_blocks_the_observer(monkeypatch):
    import asyncio

    monkeypatch.setattr("change.people.ms", lambda: 10)
    people = People()
    r = Receiver(people)
    r.calibrate([sensor("a")])
    detector = Mock(return_value=[PERSON])
    monkeypatch.setattr("change.people.Detector", lambda: detector)
    r.receive("a", IMAGE, 10)
    assert not await people.tick(FLOOR)
    assert people.loading
    r.receive("a", IMAGE[::-1], 11)
    await asyncio.wait_for(people.loading, timeout=5)
    assert await people.tick(FLOOR)
    assert np.array_equal(detector.call_args.args[0], IMAGE[::-1])


async def test_rendered_holdout_with_cached_export():
    from movers.detector import Detector, model_dir
    from sim.people import evaluate

    if not (model_dir() / "nano.onnx").is_file():
        pytest.skip("Offline suite: run python -m sim.people to fetch the pinned export")
    scores = await evaluate(Detector())
    assert not scores["night"].fp and not scores["light"].fp
    assert scores["night"].calls < scores["night"].frames
    assert scores["light"].calls < scores["light"].frames
    for scene in ("standing", "seated", "lying", "cat", "dog", "crossing"):
        assert scores[scene].errors, scene


def test_miss_does_not_refresh_last_seen():
    people = People()
    people.calibrate([sensor("a")])
    watch = people.watches["a"]
    first, _ = watch.observe("a", 1000, [PERSON], FLOOR)
    assert watch.observe("a", 1500, [], FLOOR) == []
    (again,) = watch.observe("a", 2000, [PERSON], FLOOR)
    assert first["element"]["id"] == again["element"]["id"]
    assert again["element"]["id"].startswith("seen-")
    assert again["effectiveAt"] == instant(2000)
