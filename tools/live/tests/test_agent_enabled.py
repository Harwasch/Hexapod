import asyncio
import sys
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import aiohttp
import pytest

from agent import __main__ as service
from agent import runner
from agent.evidence import Window
from agent.room import AgentStopped, Room
from agent.workspace import Blocked
from link import scene_headers


def test_modeling_headers_prefer_scoped_token_only_for_agent(monkeypatch):
    owner, agent = uuid4().hex, uuid4().hex
    monkeypatch.delenv("API_WRITE_TOKEN", raising=False)
    monkeypatch.delenv("AGENT_WRITE_TOKEN", raising=False)
    assert scene_headers(modeling=True) == {}
    monkeypatch.setenv("API_WRITE_TOKEN", owner)
    assert scene_headers(modeling=True) == {"Authorization": "Bearer " + owner}
    monkeypatch.setenv("AGENT_WRITE_TOKEN", agent)
    assert scene_headers(modeling=True) == {"Authorization": "Bearer " + agent}
    assert scene_headers() == {"Authorization": "Bearer " + owner}
    monkeypatch.delenv("API_WRITE_TOKEN")
    assert scene_headers(modeling=True) == {"Authorization": "Bearer " + agent}
    assert scene_headers() == {}


@pytest.mark.parametrize("explicit", [True, False])
async def test_poll_skips_disabled_and_wakes_with_unchanged_scene(monkeypatch, explicit):
    sid = str(uuid4())
    base = "http://localhost"
    url = f"{base}/scenes/{sid}"
    monkeypatch.setattr(sys, "argv", ["agent", url] if explicit else ["agent"])
    monkeypatch.setenv("API_BASE_URL", base)
    token = uuid4().hex
    monkeypatch.delenv("API_WRITE_TOKEN", raising=False)
    monkeypatch.setenv("AGENT_WRITE_TOKEN", token)
    monkeypatch.setenv("AGENT_MODAL_APP", "test")
    monkeypatch.setenv("AGENT_MODAL_CALL_CENTS", "10")
    monkeypatch.delenv("AGENT_AUTH", raising=False)
    monkeypatch.setenv("AGENT_PERSONAL_SCENES", sid)
    head = {
        "id": sid,
        "version": 3,
        "scanId": None,
        "stoppedAt": None,
        "keepImproving": True,
        "thumbnailVersion": 1,
    }
    state = {"lease": None, "retryAt": None, "reservedCents": {}, "tasks": []}
    polls = 0
    joined = []
    reads = []

    def get(path):
        response = MagicMock()
        if path == url + "/agent":
            reads.append(polls)
            # A disable can land between reading the list and reading status.
            value = dict(state, agentEnabled=polls != 3)
        else:
            row = dict(head, agentEnabled=polls != 1)
            value = row if explicit else [row]
        response.__aenter__.return_value = MagicMock(json=AsyncMock(return_value=value))
        return response

    async def tick(room):
        joined.append(polls)
        return False

    async def sleep(seconds):
        nonlocal polls
        polls += 1
        if polls == 6:
            raise asyncio.CancelledError

    http = MagicMock()
    http.__aenter__.return_value.get = get
    monkeypatch.setattr(service.aiohttp, "ClientSession", MagicMock(return_value=http))
    monkeypatch.setattr(service, "Room", MagicMock())
    monkeypatch.setattr(service, "tick", tick)
    monkeypatch.setattr(service, "asyncio", MagicMock(sleep=sleep))
    with pytest.raises(asyncio.CancelledError):
        await service.run()
    service.aiohttp.ClientSession.assert_called_once_with(
        headers={"Authorization": "Bearer " + token}
    )
    assert reads == [0, 2, 3, 4, 5]
    assert joined == [0, 2, 4]


def conflict(problem):
    room = Room("http://localhost")
    response = MagicMock(status=409, json=AsyncMock(return_value=problem))
    response.raise_for_status.side_effect = aiohttp.ClientResponseError(MagicMock(), (), status=409)
    room.http = MagicMock()
    room.http.request.return_value.__aenter__.return_value = response
    return room


@pytest.mark.parametrize("code", ["agent_disabled", "agent_lease_lost"])
async def test_cancelled_reservation_is_a_clean_stop(code, capsys):
    room = conflict({"code": code})
    job = runner.Job(room, {}, {"lease": {"id": "job"}}, Window([], []))

    async def run(path):
        await job.reserve(20)
        pytest.fail("A revoked lease cannot start compute")

    job.run = run
    await job.execute()
    assert room.http.request.call_count == 1
    assert "blocked" not in capsys.readouterr().out


async def test_monitor_cancels_a_busy_builder_without_recording_a_block(monkeypatch, capsys):
    room = MagicMock(api=AsyncMock(return_value={"agentEnabled": False}))
    job = runner.Job(room, {}, {"lease": {"id": "job"}}, Window([], []))
    cancelled = asyncio.Event()

    async def build(path):
        try:
            await asyncio.Future()
        finally:
            cancelled.set()

    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    job.run = build
    await job.execute()
    assert cancelled.is_set()
    room.api.assert_awaited_once_with("")
    assert "blocked" not in capsys.readouterr().out


async def test_disable_after_room_join_stops_before_downloading_frames(monkeypatch):
    room = MagicMock(api=AsyncMock(side_effect=[{"scene": {}}, {"agentEnabled": False}]))
    observe = AsyncMock()
    monkeypatch.setattr(runner, "observations", observe)
    with pytest.raises(AgentStopped):
        await runner.tick(room)
    observe.assert_not_awaited()
    assert room.api.await_count == 2


async def test_budget_conflict_is_still_a_block():
    room = conflict({"detail": "Scan budget exhausted"})
    job = runner.Job(room, {}, {"lease": {"id": "job"}}, Window([], []))
    with pytest.raises(Blocked):
        await job.reserve(20)
