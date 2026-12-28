import asyncio
import base64
from itertools import pairwise
from unittest.mock import AsyncMock, MagicMock, Mock

import aiohttp
import cv2
import numpy as np
import pytest

from change import alerts
from change.__main__ import Receiver
from change.alerts import PACE_MS, STILLS, Alerts, Clip, Watch

ROOM = np.random.default_rng(1).integers(60, 120, (360, 640, 3), np.uint8)
ROOM = cv2.GaussianBlur(ROOM, (31, 31), 0)


def door(share):
    """The room with a door that far open: a dark opening that grows."""
    out = ROOM.copy()
    out[80:300, 400 : 400 + round(120 * share)] = 5
    return out


def play(watch, frames, start=0, step=100):
    clips = [watch.offer(start + i * step, f) for i, f in enumerate(frames)]
    return [c for c in clips if c]


def test_a_still_room_sends_nothing():
    noise = np.random.default_rng(2)
    frames = [cv2.add(ROOM, noise.integers(0, 6, ROOM.shape, np.uint8)) for _ in range(200)]
    # Clouds: the whole picture gets brighter by a third.
    frames += [cv2.convertScaleAbs(ROOM, alpha=1 + i / 300) for i in range(100)]
    assert play(Watch("a"), frames) == []


def test_a_change_gives_the_view_before_it_and_how_it_ended():
    frames = [door(0)] * 50 + [door(i / 15) for i in range(15)] + [door(1)] * 60
    [clip] = play(Watch("a"), frames)
    assert clip.sensor == "a" and 4 <= len(clip.stills) <= STILLS
    assert np.array_equal(clip.stills[0][1], door(0))
    assert np.array_equal(clip.stills[-1][1], door(1))
    stamps = [t for t, _ in clip.stills]
    assert stamps == sorted(stamps) and stamps[0] < 5000 < stamps[-1]


def test_a_view_that_never_rests_is_checked_ever_less_often():
    watch = Watch("a")
    clips = play(watch, [door((i // 5) % 2) for i in range(6000)])  # Ten minutes.
    ends = [c.stills[-1][0] for c in clips]
    assert ends[0] < 10_000
    assert np.diff(ends)[-1] >= 20_000 and len(clips) < 30
    # Each picks up where the last ended, so nothing between two checks is unseen.
    assert all(b.stills[0][0] == a.stills[-1][0] for a, b in pairwise(clips))
    # After a rest it looks closely again.
    play(watch, [door(0)] * 300, start=600_000)
    play(watch, [door(1)] * 60, start=630_000)
    assert watch.pace == PACE_MS


def roster(**kinds):
    return [{"id": k, "kind": v} for k, v in kinds.items()]


def test_only_real_fixed_cameras_and_only_while_the_place_has_alerts():
    a = Alerts()
    cameras = roster(tapo="tapo", desk="browser", phone="phone")
    cameras.append({"id": "sim", "kind": "tapo", "simulated": True})
    assert not a.wants("tapo", None)
    a.calibrate(cameras, True)
    assert a.wants("tapo", None) and a.wants("desk", True)
    assert not any([a.wants("desk", None), a.wants("desk", False), a.wants("phone", True)])
    assert not a.wants("sim", None)
    a.offer("tapo", 1, ROOM)
    a.waiting.append(Clip("tapo", [(1, ROOM)]))
    a.calibrate(cameras, False)
    assert not a.wants("tapo", None) and not a.watches and not a.waiting


def test_an_unplaced_camera_is_watched_without_joining_the_placed_ones():
    now = 1_000_000
    r = Receiver()
    r.alerts.calibrate(roster(a="tapo"), True)
    r.receive("a", door(1), now)
    r.receive("b", door(1), now)
    assert set(r.alerts.watches) == {"a"} and not r.pending
    r.leave(Mock(identity="sensor:a"))
    assert not r.alerts.watches


def answer(headers, body):
    response = MagicMock(headers=headers)
    response.json = AsyncMock(return_value=body)
    context = MagicMock()
    context.__aenter__ = AsyncMock(return_value=response)
    return context


async def test_a_roster_that_cannot_be_read_stops_the_stills():
    a = Alerts()
    writer = MagicMock(scene="http://api/scenes/x")
    writer.http.get.return_value = answer({"X-Live-Alerts": "on"}, roster(a="tapo"))
    await a.refresh(writer)
    assert a.wants("a", None)
    writer.http.get.return_value = answer({}, roster(a="tapo"))  # An older API.
    await a.refresh(writer)
    assert not a.wants("a", None)
    writer.http.get.side_effect = aiohttp.ClientConnectionError
    a.calibrate(roster(a="tapo"), True)
    with pytest.raises(aiohttp.ClientError):
        await a.refresh(writer)
    assert not a.wants("a", None)


def refused(status):
    return aiohttp.ClientResponseError(Mock(), (), status=status)


async def test_stills_go_out_small_and_hits_reach_open_viewers(monkeypatch):
    monkeypatch.setattr(alerts, "RETRY_S", 0)
    hit = {"event": {"kind": "alert"}, "revision": {"version": 7}}
    writer = MagicMock(announce=AsyncMock())
    writer.request = AsyncMock(side_effect=[refused(503), [hit]])
    big = cv2.resize(door(1), (2560, 1440))
    watch = Watch("a")
    [clip] = play(watch, [cv2.resize(door(0), (2560, 1440))] * 20 + [big] * 60)
    await Alerts().send(writer, clip)
    path, body = writer.request.call_args.args
    assert path == "/alerts/check" and body["sensorId"] == "a"
    for frame in body["frames"]:
        assert len(frame["jpegBase64"]) < 400_000
        still = cv2.imdecode(np.frombuffer(base64.b64decode(frame["jpegBase64"]), np.uint8), 1)
        assert still.shape == (432, 768, 3)
    writer.announce.assert_awaited_once_with({"op": "event", "event": hit["event"]}, {"version": 7})
    # Off, or the day's checks are used: do not ask again.
    writer.request = AsyncMock(side_effect=refused(429))
    with pytest.raises(aiohttp.ClientResponseError):
        await Alerts().send(writer, clip)
    assert writer.request.await_count == 1


async def test_a_failed_check_does_not_end_the_watch(monkeypatch):
    a = Alerts()
    seen = []

    async def send(writer, clip):
        seen.append(clip.sensor)
        if len(seen) == 1:
            raise TimeoutError

    a.refresh = AsyncMock()
    a.send = send
    monkeypatch.setattr(alerts, "ms", lambda: 1000)
    a.waiting.extend(
        [Clip("a", [(0, ROOM)]), Clip("old", [(-400_000, ROOM)]), Clip("b", [(0, ROOM)])]
    )
    task = asyncio.create_task(a.run(Mock()))
    await asyncio.sleep(0.8)
    task.cancel()
    assert seen == ["a", "b"]
