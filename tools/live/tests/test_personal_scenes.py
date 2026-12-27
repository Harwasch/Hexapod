"""Personal subscription plans run only on the owner's own places (legal requirement B1)."""

import asyncio
import sys
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from agent import __main__ as service
from agent import personal, runner


def test_fail_closed_unless_listed_or_keys(monkeypatch):
    mine, theirs = str(uuid4()), str(uuid4())
    monkeypatch.delenv("AGENT_AUTH", raising=False)
    monkeypatch.delenv("AGENT_PERSONAL_SCENES", raising=False)
    assert not personal.allowed(mine)
    for listing in ("", " , ", "not-a-uuid", theirs):
        monkeypatch.setenv("AGENT_PERSONAL_SCENES", listing)
        assert not personal.allowed(mine)
    monkeypatch.setenv("AGENT_PERSONAL_SCENES", f" {mine.upper()} ,{theirs}")
    assert personal.allowed(mine) and personal.allowed(theirs)
    assert not personal.allowed(str(uuid4())) and not personal.allowed(None)
    monkeypatch.setenv("AGENT_AUTH", "subscription")
    assert not personal.allowed(str(uuid4()))
    monkeypatch.setenv("AGENT_AUTH", "keys")
    monkeypatch.delenv("AGENT_PERSONAL_SCENES")
    assert personal.allowed(str(uuid4()))


async def test_poll_claims_only_listed_places_and_logs_each_skip_once(monkeypatch, capsys):
    mine, theirs = str(uuid4()), str(uuid4())
    base = "http://localhost"
    monkeypatch.setattr(sys, "argv", ["agent"])
    monkeypatch.setenv("API_BASE_URL", base)
    monkeypatch.setenv("AGENT_WRITE_TOKEN", uuid4().hex)
    monkeypatch.setenv("AGENT_MODAL_APP", "test")
    monkeypatch.setenv("AGENT_MODAL_CALL_CENTS", "10")
    monkeypatch.delenv("AGENT_AUTH", raising=False)
    monkeypatch.setenv("AGENT_PERSONAL_SCENES", mine)
    rows = [
        {
            "id": sid,
            "version": 1,
            "scanId": None,
            "stoppedAt": None,
            "keepImproving": True,
            "thumbnailVersion": 1,
            "agentEnabled": True,
        }
        for sid in (mine, theirs)
    ]
    state = {"lease": None, "retryAt": None, "reservedCents": {}, "tasks": [], "agentEnabled": True}
    reads: list[str] = []
    polls = 0

    def get(path):
        reads.append(path)
        response = MagicMock()
        value = state if path.endswith("/agent") else rows
        response.__aenter__.return_value = MagicMock(json=AsyncMock(return_value=value))
        return response

    rooms: list[str] = []

    def room(url):
        rooms.append(url)
        return MagicMock()

    async def sleep(seconds):
        nonlocal polls
        polls += 1
        if polls == 3:
            raise asyncio.CancelledError

    http = MagicMock()
    http.__aenter__.return_value.get = get
    monkeypatch.setattr(service.aiohttp, "ClientSession", MagicMock(return_value=http))
    monkeypatch.setattr(service, "Room", room)
    monkeypatch.setattr(service, "tick", AsyncMock(return_value=True))
    monkeypatch.setattr(service, "asyncio", MagicMock(sleep=sleep))
    with pytest.raises(asyncio.CancelledError):
        await service.run()
    assert rooms and all(theirs not in url for url in rooms)
    assert not any(theirs in path for path in reads)
    lines = [line for line in capsys.readouterr().out.splitlines() if theirs in line]
    assert len(lines) == 1 and "AGENT_PERSONAL_SCENES" in lines[0]


@pytest.mark.parametrize("auth", ["subscription", "keys"])
async def test_tick_refuses_an_unlisted_scene_before_any_work(monkeypatch, capsys, auth):
    sid = str(uuid4())
    monkeypatch.setenv("AGENT_AUTH", auth)
    monkeypatch.delenv("AGENT_PERSONAL_SCENES", raising=False)
    monkeypatch.setenv("AGENT_MODAL_APP", "test")
    monkeypatch.setenv("AGENT_MODAL_CALL_CENTS", "10")
    snapshot = {"scene": {"id": sid}, "scans": [], "elements": [], "events": []}
    room = MagicMock(api=AsyncMock(side_effect=[snapshot, {"agentEnabled": True}]))
    window = MagicMock(next_job=MagicMock(return_value=None))
    observe = AsyncMock(return_value=window)
    monkeypatch.setattr(runner, "observations", observe)
    assert await runner.tick(room) is False
    if auth == "keys":
        observe.assert_awaited_once()
    else:
        observe.assert_not_awaited()
        assert sid in capsys.readouterr().out
    assert room.api.await_count == 2  # snapshot and status; never a claim
