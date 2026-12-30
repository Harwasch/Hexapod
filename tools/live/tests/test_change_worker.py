import asyncio
import struct
from unittest.mock import AsyncMock, MagicMock, call

import aiohttp
import numpy as np

from change import __main__ as worker
from change.worker import ELEMENTS_MAX_S, ELEMENTS_S, Writer, event, upsert
from sim.reality import baseline


def response_error(status):
    return aiohttp.ClientResponseError(MagicMock(), (), status=status)


async def test_observation_never_overwrites_a_model_commit(monkeypatch):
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
    model = {
        **chair.element(["kf:phone:42"]),
        "id": "agent:model:seat",
        "layer": "agent/big",
        "version": 7,
    }
    writer = Writer("http://localhost/scene")
    monkeypatch.setattr(writer, "commit", AsyncMock())
    monkeypatch.setattr(writer, "request", AsyncMock(return_value=[model]))
    monkeypatch.setattr(writer, "refine", AsyncMock())
    try:
        await writer.publish(observed.copy())
        writer.commit.assert_awaited_once_with(observed)
        writer.request.assert_not_called()
        writer.refine.assert_awaited_once()
    finally:
        await writer.close()


async def test_observer_backs_off_and_resumes_after_http_failure(monkeypatch):
    writer = MagicMock()
    writer.queue = None
    writer.load = AsyncMock(return_value=MagicMock())
    writer.connect = AsyncMock()
    writer.close = AsyncMock()
    writer.roster = AsyncMock(return_value=([], False))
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
    from protocol import Packet

    monkeypatch.setenv("LIVE_STATE", str(tmp_path))
    writer = Writer("http://localhost/scenes/" + str(uuid4()))
    floor = next(t for t in baseline() if t.name == "floor")
    # The rules-based agent's shell is no source of a floor any more.
    shell = dict(floor.element(["frame"]), layer="agent/shell")
    chunk = {"id": "mesh:phone:1", "layer": "mesh", "class": "chunk", "version": 7}
    snapshot = {"scene": {}, "elements": [shell, chunk]}
    # A 4 m square of floor, wound to face up.
    room = Packet("add", 0, (0, 0, 0, 0, 0, 4, 4, 0, 4, 4, 0, 0), 1, 0, (0, 1, 2, 0, 2, 3))
    # A moved scan keeps the original preview but has a new place-space pose.
    chunk["pose"] = [10, 1, 3, 0, 1, 0, 0]
    previews = []

    def preview(url, params):
        previews.append((url, params))
        data = room.encode()
        ctx = MagicMock()
        ctx.__aenter__.return_value.raise_for_status = MagicMock()
        ctx.__aenter__.return_value.read = AsyncMock(
            return_value=struct.pack("<II", 7, len(data)) + data
        )
        return ctx

    monkeypatch.setattr(writer, "request", AsyncMock(return_value=snapshot))
    monkeypatch.setattr(writer, "refine", AsyncMock())
    monkeypatch.setattr(writer.http, "get", preview)
    try:
        with pytest.raises(BaselinePending):
            await writer.load()
        assert previews == []
        snapshot["scans"] = [{"stoppedAt": "2026-12-20T00:00:00Z"}, {"stoppedAt": None}]
        (tile,) = (await writer.load()).tiles.active.values()
        assert tile.name == "floor" and tile.key.startswith("support:")
        assert tile.bounds[[0, 2, 3, 4, 5]] == pytest.approx([6, -1, 10, 1, 3])
        assert previews == [(writer.scene + "/chunks", [("versions", "7")])]
        snapshot.pop("scans")
        snapshot["scene"]["stoppedAt"] = "2026-12-20T00:00:00Z"
        await writer.load()
        # Each chunk version is read once.
        assert len(previews) == 1
        snapshot["elements"] = [shell]
        with pytest.raises(BaselinePending):
            await writer.load()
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


def test_registered_bridge_is_placed_but_never_used_as_change_evidence():
    receiver = worker.Receiver()
    receiver.placement.active = {"bridge"}
    cal = {
        "pose": [0, 0, 0, 0, 0, 0, 1],
        "intrinsics": [1] * 4,
        "quality": 1,
        "registration": "registered",
    }
    receiver.calibrate(
        [
            {"id": "bridge", "kind": "tapo", "bridge": True, "calibration": cal},
            {"id": "other", "kind": "tapo", "calibration": cal},
        ]
    )
    image = np.zeros((16, 16, 3), np.uint8)
    image[:, 8:] = 255
    for sid in ("bridge", "other"):
        receiver.receive(sid, image, 42)
    assert "bridge" in receiver.placement.latest
    assert set(receiver.pending) == {"other"}
    assert set(receiver.cameras) == {"other"}


async def test_mesh_reads_bundles_once_and_evicts_old_versions(monkeypatch):
    from protocol import Packet

    writer = Writer("http://localhost/scene")
    chunk = {"class": "chunk", "layer": "mesh", "pose": [0, 0, 0, 0, 0, 0, 1]}
    good = Packet("add", 0, (0, 0, 0, 0, 0, 1, 1, 0, 1), 1, 0, (0, 1, 2))
    replies = {v: good.encode() for v in range(4, 304)}
    replies |= {2: b"bad", 3: Packet("pose", 0, (0,) * 7).encode()}
    asked = []

    def bundle(url, params):
        assert url == writer.scene + "/chunks"
        versions = [int(v) for _, v in params]
        assert len(versions) <= 128
        asked.append(versions)
        # The server stops at a size limit: 100 pieces here.
        held = [v for v in sorted(versions) if v in replies][:100]
        ctx = MagicMock()
        response = ctx.__aenter__.return_value
        response.raise_for_status = MagicMock()
        response.read = AsyncMock(
            return_value=b"".join(struct.pack("<II", v, len(replies[v])) + replies[v] for v in held)
        )
        return ctx

    monkeypatch.setattr(writer.http, "get", bundle)
    try:
        rows = [dict(chunk, version=v) for v in range(1, 304)]
        assert await writer.mesh({"elements": rows}) == [good] * 300
        assert len(asked) == 4
        # Unreadable pieces are not asked for again, only the one the server left out.
        asked.clear()
        assert await writer.mesh({"elements": rows}) == [good] * 300
        assert asked == [[1]]
        assert await writer.mesh({"elements": []}) == []
        assert not writer.chunks
    finally:
        await writer.close()


async def test_low_ceiling_is_rendered_but_never_tracked_as_furniture(tmp_path, monkeypatch):
    from uuid import uuid4

    monkeypatch.setenv("LIVE_STATE", str(tmp_path))
    floor = next(t for t in baseline() if t.name == "floor")
    ceiling = floor.translate(np.array([0, 1.4, 0])).element([])
    ceiling.update({"id": "ceiling", "class": "ceiling"})
    snapshot = {"scene": {}, "elements": [floor.element([]), ceiling]}
    writer = Writer("http://localhost/scenes/" + str(uuid4()))
    monkeypatch.setattr(writer, "request", AsyncMock(return_value=snapshot))
    monkeypatch.setattr(writer, "refine", AsyncMock())
    try:
        tiles = (await writer.load()).tiles
        for _ in range(2):
            assert [box.name for box in tiles.boxes] == ["floor", "ceiling"]
            assert not tiles.shell.furniture
            assert "ceiling" not in tiles.active
            tiles.refresh()
    finally:
        await writer.close()


def test_off_axis_calibration_uses_stored_resolution():
    receiver = worker.Receiver()
    cal = {
        "pose": [0, 0, 0, 0, 0, 0, 1],
        "intrinsics": [440, 440, 332.5, 170.5],
        "resolution": [640, 360],
        "quality": 0.7,
        "registration": "registered",
    }
    receiver.calibrate([{"id": "lens", "kind": "rtsp", "calibration": cal}])
    assert np.allclose(receiver.cameras["lens"].intrinsics, [264, 264, 199.8, 102.6])


async def test_fixed_browser_register_uses_the_senders_color_matrix(monkeypatch):
    from livekit import rtc

    receiver = worker.Receiver()
    sid = "desk"

    def signal(topic, body):
        event = MagicMock(topic=topic, data=body)
        event.participant.identity = "sensor:" + sid
        receiver.data(event)

    signal("budget", b'{"fixed":true}')
    await receiver.placement.tick(
        MagicMock(elements=AsyncMock(return_value=[]), request=AsyncMock(return_value=[])),
        [{"kind": "browser", "id": sid}],
    )
    assert sid in receiver.placement.active
    receiver.placement.offer = MagicMock()
    # A uniform full-range BT.709 sample of red. The alternate conversion clips
    # green differently even on the exact same planes.
    sample = rtc.VideoFrame(4, 4, rtc.VideoBufferType.I420, bytes([54] * 16 + [99] * 4 + [255] * 4))

    async def frames():
        signal("frame", b'{"ms":1,"color":"bt709-full","k":[0.6,1.2,0.5,0.5]}')
        yield MagicMock(frame=sample)
        signal("frame", b'{"ms":2,"color":"bt601-video","k":[0.6,1.2,0.5,0.5]}')
        yield MagicMock(frame=sample)

    monkeypatch.setattr(worker.rtc, "VideoStream", lambda *args, **kwargs: frames())
    await receiver.read(sid, MagicMock())
    first, second = [c.args[1][0, 0].astype(int) for c in receiver.placement.offer.call_args_list]
    assert np.max(np.abs(first - [254, 0, 0])) <= 2
    assert np.max(np.abs(second - [247, 0, 0])) <= 2


async def test_restart_never_loses_the_source_of_a_people_row(tmp_path, monkeypatch):
    from uuid import uuid4

    monkeypatch.setenv("LIVE_STATE", str(tmp_path))
    writer = Writer("fixture/" + str(uuid4()))
    floor = next(t for t in baseline() if t.name == "floor")
    person = {"layer": "live", "class": "person", "id": "seen-a", "source": "live-people"}
    snapshot = {"elements": [floor.element([]), person]}
    monkeypatch.setattr(writer, "request", AsyncMock(return_value=snapshot))
    monkeypatch.setattr(writer, "refine", AsyncMock())
    try:
        reality = await writer.load()
        assert not reality.step(10, [])
        assert reality.previous_people == {"seen-a": "person"}
    finally:
        await writer.close()


def test_keep_feature_removal_and_lost_event_in_one_batch():
    from change.people import lost

    pair = lost("fixture", "pet", 100)
    assert pair[1]["event"]["payload"]["source"] == "live-people"
    groups = list(worker.batches([{"op": "version"}] * 127 + pair))
    assert len(groups[0]) == 127
    assert groups[1] == pair


async def test_everyone_shares_one_read_of_the_cameras_until_something_changes(monkeypatch):
    writer = Writer("http://localhost/scene")
    asked = []

    def request(method, url, json=None):
        asked.append(method)
        ctx = MagicMock()
        response = ctx.__aenter__.return_value
        response.raise_for_status = MagicMock()
        response.json = AsyncMock(return_value=[{"id": str(len(asked))}])
        response.headers = {"X-Live-People": "on"}
        return ctx

    monkeypatch.setattr(writer.http, "request", request)
    try:
        roster, people = await writer.roster()
        assert people and roster == [{"id": "1"}]
        both = await asyncio.gather(writer.sensors(), writer.sensors())
        assert [rows for rows, _ in both] == [roster, roster] and asked == ["GET"]
        await writer.request("/sensors/a/calibration", {}, "PUT")
        assert (await writer.sensors())[0] == [{"id": "3"}]
        assert asked == ["GET", "PUT", "GET"]
        assert writer.known
        writer.known = (writer.known[0] - 3, *writer.known[1:])
        await writer.sensors()
        assert len(asked) == 4
    finally:
        await writer.close()


async def test_a_place_is_read_again_only_once_it_changed(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(asyncio.get_running_loop(), "time", lambda: clock[0])
    writer = Writer.__new__(Writer)
    writer.held = None
    asked, version = [], [4]

    async def request(path, body=None, method="POST"):
        asked.append(path)
        return [version[0]] if path else {"version": version[0]}

    writer.request = request
    assert await writer.elements() == await writer.elements() == [4]
    assert asked == ["", "/elements"]
    clock[0] += ELEMENTS_S
    assert await writer.elements() == [4]
    assert asked == ["", "/elements", ""]
    version[0] = 5
    assert await writer.elements() == [4]
    clock[0] += ELEMENTS_S
    assert await writer.elements() == [5]
    asked.clear()
    clock[0] += ELEMENTS_MAX_S
    await writer.elements()
    assert asked == ["", "/elements"]
