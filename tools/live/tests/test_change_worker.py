import asyncio
from unittest.mock import AsyncMock, MagicMock, call

import aiohttp
import numpy as np

from change import __main__ as worker
from change.worker import Writer, event, upsert
from sim.reality import baseline


def response_error(status):
    return aiohttp.ClientResponseError(MagicMock(), (), status=status)


async def test_instance_conflict_does_not_rollback_observation(monkeypatch):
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
    rows = [
        [
            {
                **chair.element([f"library/instances/{v}/seat"]),
                "id": "agent:seat",
                "layer": "agent/big",
                "version": v,
            }
        ]
        for v in (7, 8)
    ]
    writer = Writer("http://localhost/scene")
    attempts = []

    async def commit(batch):
        attempts.append(batch.copy())
        if any(op.get("expectedVersion") == 7 for op in batch):
            raise response_error(409)

    monkeypatch.setattr(writer, "commit", commit)
    monkeypatch.setattr(writer, "request", AsyncMock(side_effect=rows))
    try:
        await writer.publish(observed.copy())
        assert attempts[0] == observed
        assert [attempt[0]["expectedVersion"] for attempt in attempts[1:]] == [7, 8]
        assert attempts[-1][0]["element"]["evidenceRefs"] == ["library/instances/8/seat", "cam:100"]
    finally:
        await writer.close()


async def test_observer_backs_off_and_resumes_after_http_failure(monkeypatch):
    writer = MagicMock()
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
