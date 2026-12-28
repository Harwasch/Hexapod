import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from machine import lifetime
from machine.lifetime import Beat, Lifetime, PlanLimit, beat, supervise

KIT = {"WORLDOPS_URL": "https://api.invalid/api/v1/mcp", "WORLDOPS_PLACE_KEY": "test-run"}


def test_terminal_limit_across_chunks_and_colours() -> None:
    match = PlanLimit()
    assert not match.detected("login token 123. limit warning")
    assert not match.detected("You\u2019ve hit your \x1b[3")
    assert not match.detected("1mweekly\x1b[0m lim")
    assert match.detected("it · resets tomorrow")
    assert not PlanLimit().detected("context limit reached")
    assert PlanLimit().detected("Claude usage limit reached")


def test_idle_resets_on_input_but_age_does_not() -> None:
    life = Lifetime(300, 3600, started=10)
    life.last_activity = 200
    life.check(499)
    assert life.reason is None
    life.check(500)
    assert life.reason == "idle"
    busy = Lifetime(300, 3600, started=10)
    busy.last_activity = busy.plan_limit_at = 3540
    busy.check(3550)
    assert busy.reason == "max_age"
    assert busy.ended.is_set()


def test_every_five_minutes_then_final_save_before_pause() -> None:
    life = Lifetime(300, 3600, started=0)
    events: list[str] = []
    now = 0

    async def report(body: Beat) -> bool:
        if "reason" in body:
            events.append(body["reason"])
        return False

    async def close() -> None:
        events.append("close")

    async def upload(*args: object) -> bool:
        events.append(f"save {now}")
        return True

    async def tick() -> None:
        nonlocal now
        await asyncio.sleep(0)
        now += 1
        if now in (200, 350):
            life.last_activity = now
        if now == 350:
            life.plan_limit_at = now

    with (
        patch.object(lifetime, "time") as clock,
        patch.object(asyncio, "to_thread", upload),
        patch.object(life.ended, "wait", tick),
    ):
        clock.monotonic.side_effect = lambda: now
        asyncio.run(supervise(life, KIT, report, close))

    assert events == ["save 300", "save 600", "close", "save 650", "plan_limit"]


@pytest.mark.parametrize("reason", ["idle", "max_age", "plan_limit"])
def test_failed_final_save_does_not_claim_a_resumable_pause(reason: str) -> None:
    life = Lifetime(300, 3600)
    life.stop(reason)
    report = AsyncMock()
    with patch.object(lifetime, "save", return_value=False) as save:
        asyncio.run(supervise(life, KIT, report, AsyncMock()))
    save.assert_called_once_with(KIT)
    report.assert_awaited_once_with({"state": "paused", "reason": "machine_lost"})


def test_revocation_stops_and_closes_the_terminal() -> None:
    life = Lifetime(300, 3600)
    life.plan_limit_at = life.last_activity
    report = AsyncMock(return_value=True)
    close = AsyncMock()
    with patch.object(lifetime, "save") as save:
        asyncio.run(supervise(life, KIT, report, close))
    assert life.reason == "cancelled"
    report.assert_awaited_once_with({"state": "running"})
    close.assert_awaited_once()
    save.assert_called_once_with(KIT)


@pytest.mark.parametrize("reason", [None, "idle", "max_age", "plan_limit"])
def test_beat_sends_only_state_and_reason(reason: str | None) -> None:
    client = MagicMock()
    response = client.post.return_value.__aenter__.return_value
    response.status = 200
    response.raise_for_status = MagicMock()
    response.json.return_value = {"stop": False, "reason": None}
    body: Beat = {"state": "running"} if reason is None else {"state": "paused", "reason": reason}
    assert not asyncio.run(beat(client, KIT, body))
    args, params = client.post.call_args
    assert args == ("https://api.invalid/api/v1/agent/run/beat",)
    assert params["headers"] == {"Authorization": "Bearer test-run"}
    assert params["allow_redirects"] is False
    assert params["json"] == (
        {"state": "paused", "reason": reason} if reason else {"state": "running"}
    )
    for status in (401, 403, 404):
        response.status = status
        assert asyncio.run(beat(client, KIT, body))


def test_outage_backs_off_recovers_and_keeps_saving() -> None:
    now = 0
    times: list[int] = []
    life = Lifetime(1800, 3600, started=0)

    async def report(body: Beat) -> bool:
        if body["state"] != "running":
            return False
        times.append(now)
        if now < 610 or 660 <= now < 1200:
            raise TimeoutError
        return now >= 1200

    async def tick() -> None:
        nonlocal now
        now += 1
        await asyncio.sleep(0)

    with (
        patch.object(lifetime, "time") as clock,
        patch.object(life.ended, "wait", tick),
        patch.object(asyncio, "to_thread", new_callable=AsyncMock, return_value=True) as saves,
    ):
        clock.monotonic.side_effect = lambda: now
        asyncio.run(supervise(life, KIT, report, AsyncMock()))
    assert times[:4] == [0, 1, 3, 7]
    assert now >= 1200 and life.reason == "cancelled"
    assert saves.await_count >= 4


def test_fifteen_minutes_without_a_reply_and_bounded_final_report() -> None:
    now = 0.0
    life = Lifetime(1800, 3600, started=0)
    final: list[float] = []

    async def tick(seconds: float = 1) -> None:
        nonlocal now
        now += seconds

    async def offline(body: Beat) -> bool:
        if body["state"] != "running":
            final.append(now)
        raise TimeoutError

    with (
        patch.object(lifetime, "time") as clock,
        patch.object(life.ended, "wait", tick),
        patch.object(asyncio, "sleep", tick),
        patch.object(lifetime, "save", return_value=True),
    ):
        clock.monotonic.side_effect = lambda: now
        asyncio.run(supervise(life, KIT, offline, AsyncMock()))
    assert life.reason == "machine_lost"
    assert final[:3] == [900, 901, 903]
    assert now <= 920


def test_final_report_retries_transient_errors() -> None:
    life = Lifetime(300, 3600)
    life.stop("idle")
    report = AsyncMock(side_effect=[TimeoutError(), ValueError(), False])
    with patch.object(lifetime, "save", return_value=True), patch.object(asyncio, "sleep"):
        asyncio.run(supervise(life, KIT, report, AsyncMock()))
    assert [call.args for call in report.await_args_list] == [
        ({"state": "paused", "reason": "idle"},)
    ] * 3


def test_killing_shell_during_supervisor_teardown_does_not_report_done() -> None:
    life = Lifetime(300, 3600)
    report = AsyncMock(side_effect=[asyncio.CancelledError(), False])

    async def close() -> None:
        life.finish()

    with patch.object(lifetime, "save", return_value=True), pytest.raises(asyncio.CancelledError):
        asyncio.run(supervise(life, KIT, report, close))
    report.assert_awaited_once_with({"state": "running"})
