from unittest.mock import AsyncMock, MagicMock, call

import pytest

from agent import runner
from agent.compute import Compute
from agent.workspace import Blocked


@pytest.mark.parametrize(
    ("name", "price", "used", "scan"),
    [
        ("", "10", 0, "scan"),
        ("app", "invalid", 0, "scan"),
        ("app", "0", 0, "scan"),
        ("app", "501", 0, "scan"),
        ("app", "10", 500, "scan"),
        ("app", "10", 491, None),
    ],
)
async def test_preflight_leaves_work_unclaimed_until_affordable(
    monkeypatch, capsys, name, price, used, scan
):
    monkeypatch.setenv("AGENT_MODAL_APP", name)
    monkeypatch.setenv("AGENT_MODAL_CALL_CENTS", price)
    monkeypatch.setenv("AGENT_AUTH", "keys")  # The personal-plan scope has its own tests.
    snapshot = {"scene": {"id": "place"}, "scans": [{"id": scan}] if scan else [], "sensors": []}
    status = {"reservedCents": {scan or "place": used, "other": 500}}
    claim = {"scan": scan}
    room = MagicMock()
    room.api = AsyncMock(side_effect=[snapshot, status, snapshot, status, {"lease": {"id": "j"}}])
    views = MagicMock()
    views.next_job.return_value = claim
    monkeypatch.setattr(runner, "observations", AsyncMock(return_value=views))
    execute = AsyncMock()
    monkeypatch.setattr(runner.Job, "execute", execute)
    assert not await runner.tick(room)
    execute.assert_not_called()
    assert room.api.await_args_list == [call("/snapshot"), call("/agent")]
    assert "blocked" in capsys.readouterr().out

    monkeypatch.setenv("AGENT_MODAL_APP", "app")
    monkeypatch.setenv("AGENT_MODAL_CALL_CENTS", "10")
    status["reservedCents"][scan or "place"] = 490
    assert await runner.tick(room)
    assert room.api.await_args_list[-1] == call("/agent/claim", claim)
    execute.assert_awaited_once()


async def test_optional_tool_cannot_take_the_last_judge_call(monkeypatch):
    monkeypatch.setenv("AGENT_MODAL_APP", "test")
    monkeypatch.setenv("AGENT_MODAL_CALL_CENTS", "20")
    reserve = AsyncMock()
    compute = Compute(reserve, reserved=480)
    with pytest.raises(Blocked, match="budget"):
        await compute("fit", {})
    reserve.assert_not_awaited()


def test_poll_ignores_new_frames_and_nudges_until_judging_is_available(monkeypatch):
    from datetime import UTC, datetime

    from agent.__main__ import poll_key

    entry = {"id": "scene", "scanId": "a", "version": 1, "keepImproving": True}
    status = {"reservedCents": {"a": 500}, "tasks": []}
    now = datetime.now(UTC)
    monkeypatch.setenv("AGENT_MODAL_CALL_CENTS", "10")
    monkeypatch.delenv("AGENT_MODAL_APP", raising=False)
    with pytest.raises(Blocked, match="unconfigured"):
        poll_key(entry, status, now)
    monkeypatch.setenv("AGENT_MODAL_APP", "test")
    for version in (1, 2):
        entry["version"] = version
        status["tasks"].append({"id": str(version), "due": now.isoformat()})
        with pytest.raises(Blocked, match="budget"):
            poll_key(entry, status, now)
    assert poll_key(dict(entry, scanId="b"), status, now)
    status["reservedCents"]["a"] = 490
    assert poll_key(entry, status, now)


async def test_claim_snapshot_rechecked_before_builder(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_MODAL_APP", "test")
    monkeypatch.setenv("AGENT_MODAL_CALL_CENTS", "10")
    status = {"lease": {"id": "job", "scan": "current"}, "reservedCents": {"current": 500}}
    job = runner.Job(MagicMock(), {}, status, MagicMock())
    job.models.ask = AsyncMock()
    with pytest.raises(Blocked, match="budget"):
        await job.run(tmp_path)
    job.models.ask.assert_not_awaited()


async def test_parallel_tools_share_one_judge_reserve(monkeypatch):
    import asyncio

    from agent import compute as module

    monkeypatch.setenv("AGENT_MODAL_APP", "test")
    monkeypatch.setenv("AGENT_MODAL_CALL_CENTS", "20")
    function = MagicMock()
    function.remote.aio = AsyncMock(return_value={})
    monkeypatch.setattr(module.modal.Function, "from_name", MagicMock(return_value=function))

    async def reserve(cents):
        assert cents == 20
        await asyncio.sleep(0)

    compute = Compute(reserve, reserved=460)
    results = await asyncio.gather(compute("fit", {}), compute("fit", {}), return_exceptions=True)
    assert results.count({}) == 1
    assert sum(isinstance(result, Blocked) for result in results) == 1
    await compute("judge", {})
    assert compute.cents == 40
    assert function.remote.aio.await_args_list == [call("fit", {}), call("judge", {})]
