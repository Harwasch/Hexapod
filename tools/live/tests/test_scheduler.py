import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from refine import Scheduler, Signal


async def test_refine(tmp_path, monkeypatch):
    vectors = json.loads(
        (Path(__file__).resolve().parents[3] / "packages/live/fixtures/observe.json").read_text()
    )
    signal = Signal.decode(json.loads(vectors["refine"]))
    assert json.dumps(signal.encode(), separators=(",", ":")) == vectors["refine"]
    path = tmp_path / "scene.sqlite"
    queue = Scheduler(path)
    assert not queue.submit(signal)
    session = MagicMock()
    session.get.return_value.__aenter__.return_value.raise_for_status = MagicMock()
    session.get.return_value.__aenter__.return_value.json = AsyncMock(
        return_value=json.loads(vectors["build"])
    )
    await queue.refresh(session, "scene")
    assert queue.submit(signal)
    assert not queue.submit(signal)
    work = queue.claim()
    assert work and work.change == signal
    update = Signal(signal.tile_id, 43, "disagreement")
    assert queue.submit(update)
    assert not queue.claim()
    assert queue.finish(work, committed=True)
    queue.db.close()
    queue = Scheduler(path)
    assert not queue.claim()
    await queue.refresh(session, "scene")
    monkeypatch.setattr("refine.time.time", lambda: 1000)
    late = queue.claim()
    assert late and late.change == update
    monkeypatch.setattr("refine.time.time", lambda: 1121)
    again = queue.claim()
    assert again and not queue.finish(late, committed=True)
    assert queue.finish(again, committed=False)
    assert not queue.claim()
    monkeypatch.setattr("refine.time.time", lambda: 1500)
    assert queue.finish(queue.claim(), committed=True)
    assert not queue.claim() and not queue.submit(signal)
    queue.db.close()
    with pytest.raises(ValueError):
        Signal.decode({"reason": "move", "tileId": "desk", "version": 50})


def test_worker_identity_and_durable_handoff(tmp_path):
    path = tmp_path / "room.sqlite"
    producer = Scheduler(path)
    consumer = Scheduler(path)
    producer.enabled = consumer.enabled = True
    packet = MagicMock(topic="refine", data=b'{"reason":"disagreement","tileId":"A","version":42}')
    packet.participant.identity = "viewer:x"
    producer.receive(packet)
    assert consumer.claim() is None
    packet.participant.identity = "worker:x"
    producer.receive(packet)
    packet.data = b"{}"
    producer.receive(packet)
    assert consumer.claim().change == Signal("A", 42, "disagreement")
    assert producer.claim() is None
    producer.db.close()
    consumer.db.close()


async def test_retry_requires_trusted_receipt(tmp_path):
    from refine import publish_change

    room = MagicMock()
    scheduler = Scheduler(tmp_path / "replay.sqlite")
    scheduler.enabled = True
    signal = Signal("floor-7", 42, "coverage")
    attempts = 0

    async def send(data, *, topic, reliable):
        nonlocal attempts
        attempts += 1
        assert topic == "refine" and reliable
        packet = MagicMock(topic=topic, data=data)
        packet.participant = None
        assert not scheduler.receive(packet)
        packet.participant = MagicMock(identity="worker:source")
        assert scheduler.receive(packet)
        callback = room.on.call_args.args[1]
        packet.topic = "refine.ack"
        packet.participant.identity = "viewer:untrusted" if attempts == 1 else "worker:queue"
        callback(packet)

    room.local_participant.publish_data = AsyncMock(side_effect=send)
    assert await publish_change(room, signal)
    assert attempts == 2
    room.off.assert_called_once_with(*room.on.call_args.args)
    assert scheduler.claim().change == signal
    assert not scheduler.claim()
    scheduler.db.close()


def test_listener_and_observer_share_pending_work(tmp_path):
    path = tmp_path / "scene.sqlite"
    listener, consumer = Scheduler(path), Scheduler(path)
    listener.enabled = consumer.enabled = True
    assert not consumer.pending()
    listener.submit(Signal("tile", 1, "disagreement"))
    assert consumer.pending()
    lease = consumer.claim()
    assert lease and not consumer.pending()
    assert consumer.finish(lease, committed=True)
    assert not listener.pending()
    listener.db.close()
    consumer.db.close()
