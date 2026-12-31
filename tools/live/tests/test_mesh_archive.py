import asyncio
import base64
import contextlib
import json

import aiohttp
import pytest

from buildup.mesh import MeshArchive
from protocol import Packet


def chunk(anchor: int, x: float, kind: str = "add") -> bytes:
    p = Packet(kind, 100)
    p.anchor = anchor
    p.color = 0
    p.values = (x, 0, 0, x + 1, 0, 0, x, 1, 0)
    p.indices = (0, 1, 2)
    return p.encode()


def lines(capsys: pytest.CaptureFixture[str]) -> list[dict]:
    return [json.loads(line) for line in capsys.readouterr().out.splitlines()]


def ignored(capsys: pytest.CaptureFixture[str]) -> list[dict]:
    """Refusal reports, without the per-piece save metric."""
    return [e for e in lines(capsys) if e["event"] != "mesh_saved"]


class FakeWriter:
    def __init__(self) -> None:
        self.writes: list[tuple[str, int, bytes]] = []
        self.removed: list[str] = []
        self.stored: dict[str, int] = {}
        self.fail_once = False
        self.batches: list[int] = []

    async def commit(self, element: dict, blob: bytes, expected: int = 0) -> int:
        if self.fail_once:
            self.fail_once = False
            raise aiohttp.ClientResponseError(None, (), status=409)  # type: ignore[arg-type]
        current = self.stored.get(element["id"], 0)
        if current != expected:
            raise aiohttp.ClientResponseError(None, (), status=409)  # type: ignore[arg-type]
        self.stored[element["id"]] = current + 10
        self.writes.append((element["id"], expected, blob))
        return current + 10

    async def remove(self, key: str, expected: int | None = None) -> int:
        if expected is not None and expected != self.stored.get(key, 0):
            raise aiohttp.ClientResponseError(None, (), status=409)  # type: ignore[arg-type]
        self.removed.append(key)
        self.stored.pop(key, None)
        return 1

    async def elements(self) -> list[dict]:
        return [{"id": k, "version": v} for k, v in self.stored.items()]

    async def batch(self, values: list[dict]) -> list[dict]:
        """Atomic, like POST /versions/batch: one stale version refuses them all."""
        self.batches.append(len(values))
        for value in values:
            if (
                value["op"] == "remove"
                and value.get("expectedVersion") is not None
                and value["expectedVersion"] != self.stored.get(value["id"], 0)
            ):
                raise aiohttp.ClientResponseError(None, (), status=409)  # type: ignore[arg-type]
            if (
                value["op"] == "upsert"
                and self.stored.get(value["element"]["id"], 0) != value["expectedVersion"]
            ):
                raise aiohttp.ClientResponseError(None, (), status=409)  # type: ignore[arg-type]
        results = []
        for value in values:
            if value["op"] == "remove":
                results.append({"version": await self.remove(value["id"])})
            else:
                blob = base64.b64decode(value["previewBase64"])
                version = await self.commit(value["element"], blob, value["expectedVersion"])
                results.append({"version": version})
        return results


@pytest.mark.asyncio
async def test_chunks_are_coalesced_versioned_and_removed() -> None:
    writer = FakeWriter()
    archive = MeshArchive(writer)
    archive.offer("phone", chunk(7, 0))
    archive.offer("phone", chunk(7, 5, "update"))  # newest bytes win
    archive.offer("phone", chunk(8, 0))
    await archive.flush()
    assert [(key, expected) for key, expected, _ in writer.writes] == [
        ("mesh:phone:7", 0),
        ("mesh:phone:8", 0),
    ]
    assert writer.writes[0][2] == chunk(7, 5, "update")
    archive.offer("phone", chunk(7, 9, "update"))
    await archive.flush()
    assert writer.writes[-1][:2] == ("mesh:phone:7", 10)
    remove = Packet("remove", 200)
    remove.anchor = 8
    archive.offer("phone", remove.encode())
    await archive.flush()
    assert writer.removed == ["mesh:phone:8"]


@pytest.mark.asyncio
async def test_a_restarted_worker_learns_existing_versions() -> None:
    writer = FakeWriter()
    writer.stored["mesh:phone:7"] = 40
    archive = MeshArchive(writer)
    archive.offer("phone", chunk(7, 1))
    await archive.flush()  # 409, learns version 40, keeps the chunk pending
    await archive.flush()
    assert writer.writes == [("mesh:phone:7", 40, chunk(7, 1))]


def test_element_has_both_clocks() -> None:
    from buildup.mesh import element

    packet = Packet.decode(chunk(3, 2))
    row = element("phone", packet, 555)
    assert row["deviceMs"] == 100 and row["receivedMs"] == 555
    assert row["bounds"] == [2, 0, 0, 3, 1, 0]


@pytest.mark.asyncio
async def test_first_packet_after_restart_can_remove_a_persisted_anchor() -> None:
    writer = FakeWriter()
    writer.stored["mesh:phone:7"] = 40
    archive = MeshArchive(writer)
    remove = Packet("remove", 200)
    remove.anchor = 7
    archive.offer("phone", remove.encode())
    await archive.flush()
    assert not writer.stored


class Room:
    def __init__(self) -> None:
        self.connected = True
        self.disconnected = False

    def isconnected(self) -> bool:
        return self.connected

    async def disconnect(self) -> None:
        self.disconnected = True


@pytest.mark.asyncio
async def test_disconnect_flushes_pending_mesh_changes() -> None:
    from buildup.worker import serve

    writer = FakeWriter()
    # The periodic write is far away: only the final drain can persist these.
    archive = MeshArchive(writer, interval=60)
    room = Room()

    async def phone() -> None:
        archive.offer("phone", chunk(7, 0))
        archive.offer("phone", chunk(8, 0))
        await asyncio.sleep(0.01)
        room.connected = False
        await asyncio.Event().wait()

    with pytest.raises(ExceptionGroup):
        await serve(room, archive, [phone()], set(), poll=0.005)  # type: ignore[arg-type]
    assert sorted(key for key, _, _ in writer.writes) == ["mesh:phone:7", "mesh:phone:8"]
    assert not archive.pending and room.disconnected


@pytest.mark.asyncio
async def test_a_cancelled_flush_keeps_unwritten_chunks() -> None:
    gate = asyncio.Event()

    class Slow(FakeWriter):
        async def commit(self, element: dict, blob: bytes, expected: int = 0) -> int:
            await gate.wait()
            return await super().commit(element, blob, expected)

    writer = Slow()
    archive = MeshArchive(writer)
    archive.offer("phone", chunk(7, 0))
    archive.offer("phone", chunk(8, 0))
    task = asyncio.create_task(archive.flush())
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert set(archive.pending) == {"mesh:phone:7", "mesh:phone:8"}
    gate.set()
    await archive.drain()
    assert sorted(key for key, _, _ in writer.writes) == ["mesh:phone:7", "mesh:phone:8"]


@pytest.mark.asyncio
async def test_transient_http_failure_keeps_the_whole_mesh_batch() -> None:
    class Unavailable(FakeWriter):
        async def commit(self, element: dict, blob: bytes, expected: int = 0) -> int:
            raise aiohttp.ClientResponseError(None, (), status=503)  # type: ignore[arg-type]

    archive = MeshArchive(Unavailable())
    archive.offer("phone", chunk(7, 1))
    archive.offer("phone", chunk(8, 1))
    await archive.flush()
    assert len(archive.pending) == 2


def remove(anchor: int) -> bytes:
    p = Packet("remove", 300)
    p.anchor = anchor
    return p.encode()


def budget(level: str) -> bytes:
    return json.dumps({"level": level, "pin": None, "simulated": False}).encode()


async def scanned(writer: FakeWriter, archive: MeshArchive, chunks: int = 103) -> None:
    for anchor in range(chunks):
        archive.offer("phone", chunk(anchor, anchor))
    await archive.flush()
    assert len(writer.stored) == chunks


@pytest.mark.asyncio
async def test_scan_then_stop_with_an_empty_frame_keeps_the_stored_head(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The Office scan: Stop, then a reset frame removes every anchor ever sent."""
    from buildup.worker import Camera

    writer = FakeWriter()
    archive = MeshArchive(writer)
    camera = Camera()
    camera.update("budget", budget("Scan"))
    await scanned(writer, archive)
    camera.update("budget", budget("Watch"))  # Stop: the dial leaves Scan at once
    # An older phone build removes all 103 stored chunks and 220 never stored.
    for anchor in range(323):
        archive.offer("phone", remove(anchor), scanning=camera.scanning)
    await archive.flush()
    assert len(writer.stored) == 103 and not writer.removed
    events = ignored(capsys)
    assert events == [
        {"event": "mesh_remove_burst_ignored", "reason": "stopped", "removes": 323, "chunks": 103}
    ]


@pytest.mark.asyncio
async def test_a_burst_while_still_scanning_keeps_the_stored_chunks(
    capsys: pytest.CaptureFixture[str],
) -> None:
    writer = FakeWriter()
    archive = MeshArchive(writer)
    await scanned(writer, archive, 40)
    for anchor in range(30):
        archive.offer("phone", remove(anchor))
    await archive.flush()
    assert len(writer.stored) == 40 and not writer.removed
    (event,) = ignored(capsys)
    assert event["reason"] == "burst" and event["removes"] == 30


@pytest.mark.asyncio
async def test_anchor_merges_while_scanning_still_remove() -> None:
    writer = FakeWriter()
    archive = MeshArchive(writer)
    await scanned(writer, archive, 40)
    for anchor in (3, 4, 5):
        archive.offer("phone", remove(anchor))
    archive.offer("phone", chunk(41, 2))  # the merged anchor's new batch
    await archive.flush()
    assert sorted(writer.removed) == ["mesh:phone:3", "mesh:phone:4", "mesh:phone:5"]
    assert "mesh:phone:41" in writer.stored and len(writer.stored) == 38


@pytest.mark.asyncio
async def test_a_phone_that_leaves_takes_no_unwritten_removes() -> None:
    writer = FakeWriter()
    archive = MeshArchive(writer)
    await scanned(writer, archive, 10)
    archive.offer("phone", remove(1))
    archive.offer("phone", chunk(11, 0))
    archive.offer("other", remove(1))
    archive.left("phone")
    await archive.flush()
    assert writer.removed == ["mesh:other:1"] and "mesh:phone:11" in writer.stored


@pytest.mark.asyncio
async def test_a_flush_writes_the_mesh_in_a_few_batch_requests() -> None:
    writer = FakeWriter()
    archive = MeshArchive(writer)
    for anchor in range(100):
        archive.offer("phone", chunk(anchor, anchor))
    await archive.flush()
    assert writer.batches == [32, 32, 32, 4] and len(writer.stored) == 100
    assert archive.versions["mesh:phone:7"] == 10


@pytest.mark.asyncio
async def test_saves_share_one_connection_and_survive_it_closing() -> None:
    from unittest.mock import MagicMock

    from aiohttp import web

    from buildup.worker import Writer

    peers = set()

    async def save(request: web.Request) -> web.Response:
        assert request.transport
        peers.add(request.transport.get_extra_info("peername"))
        values = await request.json()
        row = {"version": 5, "createdAt": "2026-12-27T16:28:00+00:00"}
        return web.json_response([row for _ in values] if isinstance(values, list) else row)

    app = web.Application()
    app.router.add_post("/scene/versions", save)
    app.router.add_post("/scene/versions/batch", save)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
    room = MagicMock()
    room.isconnected.return_value = False
    writer = Writer(f"http://127.0.0.1:{port}/scene", room)
    try:
        tile = {"id": "tile:1", "evidenceRefs": []}
        await writer.commit(tile, b"a")
        await writer.batch([{"op": "remove", "id": "a"}])
        await writer.remove("tile:1")
        assert len(peers) == 1
        await writer.close()
        await writer.commit(tile, b"b")
        assert len(peers) == 2
    finally:
        await writer.close()
        await runner.cleanup()


@pytest.mark.asyncio
@pytest.mark.parametrize("lost", [False, True])
async def test_writer_batch_posts_once_and_announces_each_revision(lost: bool) -> None:
    from unittest.mock import AsyncMock, MagicMock

    from aiohttp import web
    from livekit.rtc.participant import PublishDataError

    from buildup.worker import Writer

    seen: list[list[dict]] = []

    async def batch(request: web.Request) -> web.Response:
        values = await request.json()
        seen.append(values)
        return web.json_response(
            [
                {"version": 5 + i, "createdAt": "2026-12-23T16:14:32+00:00", "op": v["op"]}
                for i, v in enumerate(values)
            ]
        )

    app = web.Application()
    app.router.add_post("/scene/versions/batch", batch)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
    room = MagicMock()
    room.isconnected.return_value = True
    room.local_participant.publish_data = AsyncMock()
    if lost:
        room.local_participant.publish_data.side_effect = [PublishDataError("offline"), None]
    try:
        writer = Writer(f"http://127.0.0.1:{port}/scene", room)
        archive = MeshArchive(writer)
        archive.offer("phone", chunk(1, 0))
        archive.offer("phone", remove(2))
        await archive.flush()
        assert not archive.pending
        await writer.close()
    finally:
        await runner.cleanup()
    assert len(seen) == 1 and [v["op"] for v in seen[0]] == ["upsert", "remove"]
    assert seen[0][0]["expectedVersion"] == 0 and archive.versions == {"mesh:phone:1": 5}
    deltas = [json.loads(c.args[0]) for c in room.local_participant.publish_data.call_args_list]
    assert [(d["op"], d["version"]) for d in deltas] == [("upsert", 5), ("remove", 6)]
    assert deltas[0]["element"]["id"] == "mesh:phone:1" and deltas[1]["id"] == "mesh:phone:2"


@pytest.mark.parametrize("leave", [True, False])
async def test_refused_removes_preserve_unwritten_bytes(leave: bool) -> None:
    writer = FakeWriter()
    archive = MeshArchive(writer)
    for i in range(20):
        archive.offer("phone", chunk(i, i))
        archive.offer("phone", remove(i))
    if leave:
        archive.left("phone")
    await archive.flush()
    assert not writer.removed and len(writer.stored) == 20


async def test_pin_is_a_stream_setting_and_cannot_establish_recording() -> None:
    from buildup.worker import Camera

    class Pinned(FakeWriter):
        async def recording_sensors(self) -> set[str]:
            return {"recording"}

    writer = Pinned()
    archive = MeshArchive(writer)
    camera = Camera()
    for sid, level in [("recording", "Live"), ("stopped", "Scan")]:
        camera.update("budget", json.dumps({"level": level, "pin": level}).encode())
        archive.offer(sid, remove(1), scanning=camera.mesh_scanning)
    await archive.flush()
    assert writer.removed == ["mesh:recording:1"]


async def test_leave_during_a_flush_discards_only_unsent_removes() -> None:
    class Disconnect(FakeWriter):
        async def batch(self, values: list[dict]) -> list[dict]:
            archive.left("phone")
            return await super().batch(values)

    writer = Disconnect()
    archive = MeshArchive(writer)
    for i in range(32):
        archive.offer("other", chunk(i, i))
    archive.offer("phone", remove(1))
    archive.offer("phone", chunk(2, 0))
    await archive.flush()
    assert not writer.removed and len(writer.stored) == 33


async def test_timeout_after_commit_does_not_replay_the_group() -> None:
    class LostResponse(FakeWriter):
        last: dict

        async def batch(self, values: list[dict]) -> list[dict]:
            results = await super().batch(values)
            if len(self.batches) == 1:
                self.last = values[0]["element"]
                raise TimeoutError
            return results

        async def elements(self) -> list[dict]:
            return [dict(self.last, version=10)]

    writer = LostResponse()
    archive = MeshArchive(writer)
    archive.offer("phone", chunk(1, 0))
    archive.offer("phone", remove(2))
    await archive.flush()
    await archive.drain(pause=0)
    assert len(writer.writes) == 1 and writer.removed == ["mesh:phone:2"]
    assert archive.versions == {"mesh:phone:1": 10}


@pytest.mark.parametrize("status", [404, 405, 409, 413, 422])
async def test_cancelled_fallback_never_repeats_confirmed_singles(status: int) -> None:
    class Older(FakeWriter):
        cancelled = False

        async def batch(self, values: list[dict]) -> list[dict]:
            raise aiohttp.ClientResponseError(None, (), status=status)  # type: ignore[arg-type]

        async def commit(self, element: dict, blob: bytes, expected: int = 0) -> int:
            if element["id"].endswith(":2") and not self.cancelled:
                self.cancelled = True
                raise asyncio.CancelledError
            return await super().commit(element, blob, expected)

    writer = Older()
    archive = MeshArchive(writer)
    archive.offer("phone", chunk(1, 1))
    archive.offer("phone", chunk(2, 2))
    with pytest.raises(asyncio.CancelledError):
        await archive.flush()
    assert list(archive.pending) == ["mesh:phone:2"]
    await archive.drain(pause=0)
    assert [k for k, _, _ in writer.writes] == ["mesh:phone:1", "mesh:phone:2"]


async def test_conflict_does_not_delete_a_newer_chunk() -> None:
    writer = FakeWriter()
    archive = MeshArchive(writer)
    await scanned(writer, archive, 2)
    writer.stored["mesh:phone:1"] = 30
    archive.offer("phone", remove(1))
    archive.offer("phone", chunk(0, 8))
    await archive.drain(pause=0)
    assert writer.stored == {"mesh:phone:0": 20, "mesh:phone:1": 30}


@pytest.mark.asyncio
async def test_each_saved_piece_reports_its_wait_since_first_receipt(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    now = [1000]
    monkeypatch.setattr("buildup.mesh.ms", lambda: now[0])
    writer = FakeWriter()
    archive = MeshArchive(writer)
    archive.offer("phone", chunk(7, 0))
    now[0] = 1400
    archive.offer("phone", chunk(7, 1, "update"))  # coalesced: still waiting since 1000
    now[0] = 2600
    await archive.flush()
    archive.offer("phone", chunk(7, 2, "update"))
    now[0] = 3000
    archive.offer("phone", chunk(8, 0))
    now[0] = 3100
    await archive.flush()
    saved = [(e["id"], e["op"], e["lagMs"]) for e in lines(capsys)]
    assert saved == [
        ("mesh:phone:7", "upsert", 1600),
        ("mesh:phone:7", "upsert", 500),
        ("mesh:phone:8", "upsert", 100),
    ]


@pytest.mark.asyncio
async def test_an_update_during_a_save_waits_only_from_the_stored_bytes(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    now = [1000]
    monkeypatch.setattr("buildup.mesh.ms", lambda: now[0])

    class Midway(FakeWriter):
        async def batch(self, values: list[dict]) -> list[dict]:
            if not self.batches:
                now[0] = 1500
                archive.offer("phone", chunk(7, 1, "update"))
                now[0] = 1800
            return await super().batch(values)

    archive = MeshArchive(Midway())
    archive.offer("phone", chunk(7, 0))
    await archive.flush()
    now[0] = 2000
    await archive.flush()
    # The second save cannot claim the first save's receipt at 1000.
    assert [e["lagMs"] for e in lines(capsys)] == [800, 1000]


async def running(archive: MeshArchive, until, timeout: float = 2.0) -> None:
    task = asyncio.create_task(archive.run())
    try:
        async with asyncio.timeout(timeout):
            while not until():
                await asyncio.sleep(0.01)
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


@pytest.mark.asyncio
async def test_a_piece_is_written_shortly_after_it_arrives() -> None:
    writer = FakeWriter()
    archive = MeshArchive(writer, interval=0.05, rewrite=0.3)
    loop = asyncio.get_running_loop()

    async def until(done) -> float:
        async with asyncio.timeout(1.0):
            while not done():
                await asyncio.sleep(0.005)
        return loop.time()

    task = asyncio.create_task(archive.run())
    try:
        start = loop.time()
        archive.offer("phone", chunk(7, 0))
        archive.offer("phone", chunk(8, 0))
        # The old fixed tick waited up to 2 s before the first request.
        saved = await until(lambda: writer.writes)
        assert saved - start < 0.5
        archive.offer("phone", chunk(9, 0))  # a new chunk: prompt again
        archive.offer("phone", chunk(7, 1, "update"))  # a rewrite waits `rewrite`
        assert await until(lambda: len(writer.writes) == 3) - saved < 0.25
        assert await until(lambda: len(writer.writes) == 4) - saved >= 0.3
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
    assert writer.batches == [2, 1, 1]


@pytest.mark.asyncio
async def test_a_reset_spread_over_several_short_windows_is_still_one_burst(
    capsys: pytest.CaptureFixture[str],
) -> None:
    writer = FakeWriter()
    archive = MeshArchive(writer, interval=0.02, settle=0.3)
    await scanned(writer, archive, 40)
    task = asyncio.create_task(archive.run())
    try:
        # Six flush windows pass while 30 removes trickle in; each window alone
        # would hold fewer than BURST removes.
        for anchor in range(30):
            archive.offer("phone", remove(anchor))
            await asyncio.sleep(0.005)
        async with asyncio.timeout(2):
            while archive.pending:
                await asyncio.sleep(0.01)
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
    assert len(writer.stored) == 40 and not writer.removed
    (event,) = ignored(capsys)
    assert event["reason"] == "burst" and event["removes"] == 30


@pytest.mark.asyncio
async def test_a_failed_write_waits_for_the_retry_delay() -> None:
    class Down(FakeWriter):
        async def batch(self, values: list[dict]) -> list[dict]:
            self.batches.append(len(values))
            raise aiohttp.ClientResponseError(None, (), status=503)  # type: ignore[arg-type]

    writer = Down()
    archive = MeshArchive(writer, interval=0.01, retry=0.3)
    archive.offer("phone", chunk(7, 0))
    with pytest.raises(TimeoutError):
        await running(archive, lambda: len(writer.batches) > 1, timeout=0.2)
    assert writer.batches == [1]


@pytest.mark.asyncio
async def test_a_steady_trickle_of_merges_is_not_held_forever() -> None:
    """Removes < settle apart for longer than the maximum hold still get written."""
    writer = FakeWriter()
    archive = MeshArchive(writer, interval=0.02, settle=0.1, hold=0.3)
    await scanned(writer, archive, 100)
    task = asyncio.create_task(archive.run())
    try:
        for anchor in range(12):  # 0.6 s of removes, 50 ms apart
            archive.offer("phone", remove(anchor))
            await asyncio.sleep(0.05)
        # Still arriving, yet the first merges have waited past the 0.3 s hold.
        assert writer.removed
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


@pytest.mark.asyncio
async def test_a_changing_chunk_is_rewritten_no_more_often_than_the_old_tick() -> None:
    writer = FakeWriter()
    archive = MeshArchive(writer, interval=0.01, rewrite=0.3)
    task = asyncio.create_task(archive.run())
    try:
        start = asyncio.get_running_loop().time()
        for i in range(40):  # one chunk updating every 15 ms for 0.6 s
            archive.offer("phone", chunk(7, i, "add" if i == 0 else "update"))
            await asyncio.sleep(0.015)
        first = writer.writes[0]
        async with asyncio.timeout(2):
            while archive.pending:
                await asyncio.sleep(0.01)
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
    # The first save is prompt; later saves of the same chunk are rewrite apart.
    assert first[0] == "mesh:phone:7"
    assert len(writer.writes) <= 1 + (asyncio.get_running_loop().time() - start) / 0.3 + 1
    assert writer.writes[-1][2] == chunk(7, 39, "update")


@pytest.mark.asyncio
async def test_a_slow_surface_save_does_not_hold_up_photos() -> None:
    from unittest.mock import MagicMock

    from aiohttp import web

    from buildup.worker import PHOTO_SAVES, Writer

    slow = asyncio.Event()
    open_now = most = 0
    row = {"version": 5, "createdAt": "2026-12-30T22:56:00+00:00"}

    async def batch(request: web.Request) -> web.Response:
        values = await request.json()
        await slow.wait()
        return web.json_response([row for _ in values])

    async def single(request: web.Request) -> web.Response:
        nonlocal open_now, most
        await request.json()
        open_now += 1
        most = max(most, open_now)
        await asyncio.sleep(0.05)
        open_now -= 1
        return web.json_response(row)

    app = web.Application()
    app.router.add_post("/scene/versions", single)
    app.router.add_post("/scene/versions/batch", batch)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
    room = MagicMock()
    room.isconnected.return_value = False
    writer = Writer(f"http://127.0.0.1:{port}/scene", room)
    surface = asyncio.create_task(writer.batch([{"op": "remove", "id": "mesh:phone:1"}]))
    try:
        await asyncio.sleep(0.05)
        photos = [
            writer.commit({"id": f"kf:phone:{i}", "evidenceRefs": ["phone"]}, b"a")
            for i in range(3 * PHOTO_SAVES)
        ]
        async with asyncio.timeout(3):
            await asyncio.gather(*photos)
        assert not surface.done()
        # A few at once, never all of them.
        assert most == PHOTO_SAVES
        # The surface keeps its own order: a single write of it waits for the batch.
        late = asyncio.create_task(writer.commit({"id": "mesh:phone:2", "evidenceRefs": []}, b"b"))
        await asyncio.sleep(0.1)
        assert not late.done()
        slow.set()
        async with asyncio.timeout(3):
            await asyncio.gather(surface, late)
    finally:
        slow.set()
        await asyncio.gather(surface, return_exceptions=True)
        await writer.close()
        await runner.cleanup()
