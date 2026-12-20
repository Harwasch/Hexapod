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
