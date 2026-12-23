import asyncio
from unittest.mock import AsyncMock, MagicMock, call

import aiohttp
import numpy as np

from change import __main__ as worker
from change.worker import Writer, event, upsert
from sim.reality import baseline


def response_error(status):
    return aiohttp.ClientResponseError(MagicMock(), (), status=status)


async def test_observation_only_updates_live_tiles_and_refines_photo(monkeypatch):
    chair = next(t for t in baseline() if t.name == "chair")
    moved = chair.translate(np.array([0.5, 0, -1.5]))
    motion = event(
        "moved",
        chair.key,
        100,
        previous=chair.element([]),
        current=moved.element([]),
        evidenceRefs=["cam:100"],
    )
    observed = [upsert(moved.element([]), 100), motion]
    writer = Writer("http://localhost/scene")
    commit, refine, request = AsyncMock(), AsyncMock(), AsyncMock(return_value=[])
    monkeypatch.setattr(writer, "commit", commit)
    monkeypatch.setattr(writer, "refine", refine)
    monkeypatch.setattr(writer, "request", request)
    try:
        await writer.publish(observed.copy())
        commit.assert_awaited_once_with(observed)
        request.assert_not_called()
        refine.assert_awaited_once()
    finally:
        await writer.close()


async def test_observer_backs_off_and_resumes_after_http_failure(monkeypatch):
    writer = MagicMock()
    writer.queue = None
    writer.load = AsyncMock(return_value=MagicMock())
    writer.connect = AsyncMock()
    writer.close = AsyncMock()
    writer.request = AsyncMock(return_value=[])
    writer.room.local_participant.publish_data = AsyncMock()
    writer.publish = AsyncMock(side_effect=[response_error(503), asyncio.CancelledError()])
    monkeypatch.setattr(worker, "Writer", lambda _: writer)
    sleep = AsyncMock()
    monkeypatch.setattr(worker.asyncio, "sleep", sleep)
    try:
        await worker.run("http://localhost/scene")
    except asyncio.CancelledError:
        pass
    assert writer.publish.await_count == 2
    assert call(0.5) in sleep.await_args_list
    writer.close.assert_awaited_once()


def test_registration_loss_disables_observation():
    receiver = worker.Receiver()
    calibration = {"pose": [0, 0, 0, 0, 0, 0, 1], "intrinsics": [1] * 4, "quality": 1}
    for status in ["registered", "drift", "lost"]:
        receiver.calibrate([{"id": "tapo", "calibration": dict(calibration, registration=status)}])
        assert ("tapo" in receiver.cameras) == (status == "registered")


async def test_wait_for_measured_floor_and_stop_before_observing(tmp_path, monkeypatch):
    from uuid import uuid4

    import pytest

    from change.worker import BaselinePending

    monkeypatch.setenv("LIVE_STATE", str(tmp_path))
    writer = Writer("http://localhost/scenes/" + str(uuid4()))
    floor = next(t for t in baseline() if t.name == "floor")
    snapshot = {"scene": {}, "elements": [dict(floor.element(["frame"]), layer="agent/shell")]}
    monkeypatch.setattr(writer, "request", AsyncMock(return_value=snapshot))
    monkeypatch.setattr(writer, "refine", AsyncMock())
    try:
        with pytest.raises(BaselinePending):
            await writer.load()
        snapshot["scans"] = [{"stoppedAt": "2026-12-20T00:00:00Z"}, {"stoppedAt": None}]
        with pytest.raises(BaselinePending):
            await writer.load()
        snapshot["elements"][0]["id"] = "agent:model:floor"
        assert (await writer.load()).tiles.active["agent:model:floor"].name == "floor"
        snapshot.pop("scans")
        snapshot["scene"]["stoppedAt"] = "2026-12-20T00:00:00Z"
        assert (await writer.load()).tiles.active["agent:model:floor"].name == "floor"
    finally:
        await writer.close()


def test_fixed_camera_cannot_override_registration_with_drifting_packet():
    from protocol import Packet

    receiver = worker.Receiver()
    pose = (0, 0, 0, 0, 0, 0, 1)
    cal = {"pose": pose, "intrinsics": [1] * 4, "quality": 1, "registration": "registered"}
    receiver.calibrate([{"id": "cam", "kind": "tapo", "calibration": cal}])
    image = np.arange(128, dtype=np.uint8).reshape(8, 16, 1).repeat(3, axis=2)
    image[:, 8:] = 255
    receiver.times["cam"] = 20
    receiver.poses["cam"] = Packet("pose", 20, (0.1, *pose[1:]))
    receiver.receive("cam", image, 20)
    assert not receiver.pending
    receiver.times["cam"] = 40
    receiver.poses["cam"] = Packet("pose", 40, pose)
    receiver.receive("cam", image, 40)
    assert "cam" in receiver.pending


def test_visit_uses_registered_phone_lens_and_skips_pre_scan_moves():
    from change.worker import predates
    from protocol import Packet

    receiver = worker.Receiver()
    receiver.calibrate([{"id": "new", "kind": "phone"}])
    packet = MagicMock(topic="frame", data=b'{"ms":42,"k":[0.8,1.25,0.5,0.5]}')
    packet.participant.identity = "sensor:new"
    receiver.data(packet)
    image = np.arange(128, dtype=np.uint8).reshape(8, 16, 1).repeat(3, axis=2)
    image[:, 8:] = 255
    receiver.receive("new", image, 42)
    assert not receiver.pending
    pose = (1, 2, 3, 0, 0, 0, 1)
    receiver.poses["new"] = Packet("pose", 42, pose)
    receiver.receive("new", image, 42)
    assert receiver.pending["new"].camera.pose == pose
    assert receiver.pending["new"].camera.intrinsics == (384 * 0.8, 270, 192, 108)
    assert not predates({"createdAt": "2026-12-02T00:00Z"}, {"time": "2026-12-01T00:00Z"})
