"""Room hints share the scan without claiming work or polling."""

import asyncio
import io
import os
import struct
import sys
import weakref
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from PIL import Image

from draw import preload
from draw.room import Room
from draw.worker import Client


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(preload, "enough_memory", lambda: True)
    rows = [
        {
            "id": "photo",
            "version": 1,
            "layer": "photo",
            "class": "keyframe",
            "evidenceRefs": ["scan"],
            "pose": [0, 0, 0, 0, 0, 0, 1],
            "receivedMs": 1,
        }
    ]
    jpeg = io.BytesIO()
    Image.new("RGB", (160, 90)).save(jpeg, "JPEG")
    data = struct.pack("<4sHH4fH", b"T2KF", 1, 1, 1.0, 1.0, 0.5, 0.5, 1000) + jpeg.getvalue()
    client = Client("", MagicMock(), Room())
    client.get = AsyncMock(return_value={"elements": rows, "scans": []})
    client.thumbnail = AsyncMock(return_value=data)
    client.post = AsyncMock()
    return client


def notice(client, sender="viewer:a", topic="draw-open", data=b"{}", draw="1"):
    client.room.data(
        SimpleNamespace(
            topic=topic,
            participant=SimpleNamespace(identity=sender, attributes={"draw": draw} if draw else {}),
            data=data,
        )
    )


async def test_open_once_renew_close_and_two_viewers(client):
    for draw in [None, "0"]:
        notice(client, draw=draw)
    assert not client.preload.viewers and not client.renewal and not client.preload.task
    notice(client, topic="draw-ready", draw=None)
    assert client.room.requested.is_set()
    client.room.requested.clear()
    for sender in ["sensor:x", "worker:x", "other"]:
        notice(client, sender)
    for value in [b"[]", b"{ }", b'{"job":1}']:
        notice(client, data=value)
    assert not client.preload.task and not client.room.requested.is_set()
    for _ in range(8):
        notice(client)
    timer = client.preload.viewers["viewer:a"]
    notice(client, draw=None)
    assert client.preload.viewers["viewer:a"] is timer
    await client.preload.task
    frame = weakref.ref(client.scan_cache.value[0][0])
    notice(client, "viewer:b")
    notice(client, topic="draw-close")
    assert frame() is not None
    client.get.assert_awaited_once_with("/draw/snapshot")
    client.thumbnail.assert_awaited_once()
    client.post.assert_not_called()
    client.room.leave(SimpleNamespace(identity="viewer:b"))
    await asyncio.sleep(0)
    assert client.scan_cache.value is None and frame() is None


async def test_join_snapshot_and_previews(client):
    gate = asyncio.Event()

    async def get(_):
        await gate.wait()
        return client.get.return_value

    client.get.side_effect = get
    notice(client)
    await asyncio.sleep(0)
    reading = asyncio.create_task(client.preload.snapshot())
    await asyncio.sleep(0)
    gate.set()
    rows = await reading
    await client.preload.join(rows, "fixed")
    assert client.scan_cache.value
    client.get.assert_awaited_once()
    client.thumbnail.assert_awaited_once()
    await client.preload.close()


async def test_changed_snapshot_or_hidden_excludes_old_evidence(client):
    notice(client)
    await client.preload.task
    rows = await client.preload.snapshot()
    assert client.get.await_count == 2
    from draw.scene import read_scene

    async def load(hidden=None):
        return await read_scene(
            rows, client.preview, hidden, cache=client.scan_cache, small=client.thumbnail
        )

    assert (await load("fixed"))[0]
    client.thumbnail.assert_awaited_once()
    rows[0]["pose"][0] += 1
    await load()
    assert client.thumbnail.await_count == 2
    assert not (await load(rows[0]["evidenceRefs"][0]))[0]
    await client.preload.close()


async def test_expiry_and_cancelled_download(client, monkeypatch):
    monkeypatch.setattr(preload, "OPEN_SECONDS", 0.05)
    started, cancelled = asyncio.Event(), asyncio.Event()

    async def blocked(_):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    client.thumbnail.side_effect = blocked
    notice(client)
    await asyncio.wait_for(started.wait(), 1)
    await asyncio.wait_for(cancelled.wait(), 1)
    await client.preload.close()
    assert not client.scan_cache.value and not client.preload.viewers


async def test_low_memory_and_cooling_without_view(client, monkeypatch):
    monkeypatch.setattr(preload, "enough_memory", lambda: False)
    notice(client)
    await asyncio.sleep(0)
    client.get.assert_not_called()
    notice(client, topic="draw-close")
    client.scan_cache.value = ([], None, set())
    client.warm()
    await client.cool()
    assert client.scan_cache.value is None


@pytest.mark.skipif(sys.platform != "linux", reason="per-thread nice")
async def test_priority_does_not_escape_early_executor(client, monkeypatch):
    from draw import scene

    priorities = []
    index = scene.index_scans

    def observe(*args):
        priorities.append(os.nice(0))
        return index(*args)

    monkeypatch.setattr(scene, "index_scans", observe)
    before = os.nice(0)
    notice(client)
    await client.preload.task
    assert priorities == [19]
    assert os.nice(0) == before == await asyncio.to_thread(os.nice, 0)
    await client.preload.close()


async def test_close_during_join_defers_eviction_until_settlement(client):
    started, release = asyncio.Event(), asyncio.Event()

    async def thumbnail(_):
        started.set()
        await release.wait()
        return client.thumbnail.return_value

    client.thumbnail.side_effect = thumbnail
    notice(client)
    await started.wait()
    client.preload.drawing = True
    rows = await client.preload.snapshot()
    notice(client, topic="draw-close")
    assert client.preload.drop_after_draw
    release.set()
    result = await client.preload.join(rows, "fixed")
    assert result and len(result[0]) == 1
    client.thumbnail.assert_awaited_once()
    client.preload.drawing = False
    await client.preload.close()
    assert not client.scan_cache.value


async def test_cancel_mid_index_releases_buffers(client, monkeypatch):
    import time

    from draw import scene
    from register.mesh import checkpoint

    started = asyncio.Event()
    loop = asyncio.get_running_loop()
    refs = []

    def index(scans, *_):
        refs.append(weakref.ref(scans[0]))
        loop.call_soon_threadsafe(started.set)
        while True:
            time.sleep(0.001)
            checkpoint()

    monkeypatch.setattr(scene, "index_scans", index)
    notice(client)
    await asyncio.wait_for(started.wait(), 2)
    await asyncio.wait_for(client.preload.close(), 2)
    await asyncio.sleep(0)
    assert not client.scan_cache.value and refs[0]() is None


@pytest.mark.parametrize("low", ["host", "group", "parent", None])
def test_memory_checks_include_ancestors(monkeypatch, low):
    margin = preload.MIN_FREE_BYTES
    files = {
        "/proc/meminfo": "MemAvailable: " + str(margin // 1024 - int(low == "host")) + " kB",
        "/proc/self/cgroup": "0::/parent/group",
    }
    for path, name in [("/parent", "parent"), ("/parent/group", "group")]:
        base = "/sys/fs/cgroup" + path
        files[base + "/memory.max"] = str(margin + 100)
        files[base + "/memory.current"] = str(100 + int(name == low))
    monkeypatch.setattr(preload.sys, "platform", "linux")
    monkeypatch.setattr(preload.Path, "read_text", lambda self: files[str(self)])
    monkeypatch.setattr(preload.Path, "exists", lambda self: str(self) in files)
    assert preload.enough_memory() == (low is None)


async def test_repeated_open_close_does_not_start_many_reads(client):
    notice(client)
    await client.preload.task
    for _ in range(10):
        notice(client, topic="draw-close")
        notice(client)
    await asyncio.sleep(0)
    client.get.assert_awaited_once()
    await client.preload.close()
    assert client.preload.delayed is None


async def test_join_switches_remaining_batches_to_regular_pool(client, monkeypatch):
    from threading import get_native_id

    from draw import scene

    rows = client.get.return_value["elements"]
    rows.extend([dict(rows[0], version=i) for i in range(2, 10)])
    index = scene.index_scans
    threads = []

    def observe(*args):
        threads.append(get_native_id())
        if len(threads) == 1:
            client.preload.drawing = True
        return index(*args)

    monkeypatch.setattr(scene, "index_scans", observe)
    notice(client)
    await client.preload.task
    assert len(set(threads)) == 2 and client.thumbnail.await_count == 9
    client.preload.drawing = False
    await client.preload.close()
