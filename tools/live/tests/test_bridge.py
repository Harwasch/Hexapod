import asyncio

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from hub import bridge
from hub.pump import retry
from protocol import PRESETS


def test_reconnect_bounds_and_high_profile():
    assert all(0.5 * min(30, 2**i) <= retry(i) <= min(30, 2**i) for i in range(50))
    assert {level for level, preset in PRESETS.items() if preset.mesh} == {"Live", "Scan"}


async def test_lease_retries_until_explicit_revocation(monkeypatch, capsys):
    revoked = {"code": "tapo_bridge_revoked"}
    responses = [
        web.json_response({"detail": "Unauthorized"}, status=401),
        web.Response(text="proxy", status=401),
        web.Response(status=403),
        web.json_response(revoked, status=404),
        web.Response(text="{", content_type="application/json", status=401),
        web.json_response([], status=401),
        web.Response(status=503),
        web.Response(text="maintenance"),
        web.json_response(revoked, status=401),
    ]
    attempts = []

    async def lease(request):
        return responses.pop(0)

    app = web.Application()
    app.router.add_post("/lease", lease)
    monkeypatch.setattr(bridge, "retry", lambda n: attempts.append(n) or 0)
    async with TestServer(app) as server, asyncio.timeout(5):
        await bridge.run("test", str(server.make_url("/")).rstrip("/"))
    assert attempts == list(range(8))
    assert capsys.readouterr().out.splitlines() == ["idle"] * 8 + ["revoked"]


async def test_publish_requires_revocation_code():
    responses = [
        web.json_response({"code": "unavailable"}, status=401),
        web.json_response({"code": "tapo_bridge_revoked"}, status=401),
    ]

    async def publish(request):
        return responses.pop(0)

    app = web.Application()
    app.router.add_post("/publish", publish)
    async with TestServer(app) as server, aiohttp.ClientSession() as http:
        with pytest.raises(ConnectionError):
            await bridge.authorize(http, str(server.make_url("/")).rstrip("/"), "publish")
        with pytest.raises(bridge.Revoked):
            await bridge.authorize(http, str(server.make_url("/")).rstrip("/"), "publish")


@pytest.mark.parametrize("direct", [False, True])
async def test_live_uses_a_second_reader_only_for_direct_cameras(monkeypatch, direct):
    from unittest.mock import AsyncMock, Mock

    from livekit import rtc

    from hub import pump

    sub = Mock(last=None)
    link = Mock()
    link.room.connection_state = rtc.ConnectionState.CONN_CONNECTED

    async def live(_):
        link.room.connection_state = rtc.ConnectionState.CONN_DISCONNECTED
        return "Live"

    link.update = AsyncMock(side_effect=live)
    reader = Mock(return_value=Mock(last=None))
    monkeypatch.setattr(pump, "Reader", reader)
    await pump.pump(link, sub, "main" if direct else None)
    if direct:
        reader.assert_called_once_with("main")
    else:
        reader.assert_not_called()


async def test_recycled_video_receiver_cannot_write_under_the_old_sensor():
    from types import SimpleNamespace

    from livekit import rtc

    from register.streams import follow_video

    room = rtc.EventEmitter()
    tasks = set()
    readers = {}
    camera = SimpleNamespace(identity="sensor:a")

    async def read(sid, track):
        assert sid == "a"
        readers[track.sid] = asyncio.current_task()
        await asyncio.Event().wait()

    follow_video(room, tasks, read)
    first, second, third = [
        SimpleNamespace(sid=sid, kind=rtc.TrackKind.KIND_VIDEO) for sid in "123"
    ]
    room.emit("track_subscribed", first, first, camera)
    await asyncio.sleep(0)
    room.emit("track_subscribed", second, second, camera)
    room.emit("track_unpublished", first, camera)
    await asyncio.sleep(0)
    assert readers["1"].cancelled() and not readers["2"].done()
    room.emit("track_unsubscribed", second, second, camera)
    await asyncio.sleep(0)
    assert readers["2"].cancelled()
    room.emit("track_subscribed", third, third, camera)
    await asyncio.sleep(0)
    room.emit("participant_disconnected", camera)
    await asyncio.sleep(0)
    assert readers["3"].cancelled()
