"""Exercise both installed SDKs against in-memory wire responses."""

import asyncio
import json
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import httpx2
import modal
import pytest
from anthropic import AsyncAnthropic
from openai import AsyncOpenAI

from runner import loop, retry
from runner.api import Json, RunAPI
from runner.money import ASTRA, LIMIT, OPUS, worst_case


class Clock:
    def __init__(self) -> None:
        self.time = 0.0
        self.waiting = asyncio.Event()
        self.waits: list[float] = []

    def now(self) -> float:
        return self.time

    async def sleep(self, seconds: float) -> None:
        self.waits.append(seconds)
        self.time += seconds
        self.waiting.set()
        await asyncio.sleep(0)


@pytest.fixture(autouse=True)
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    fake = Clock()
    monkeypatch.setattr(retry, "now", fake.now)
    monkeypatch.setattr(retry, "sleep", fake.sleep)
    return fake


FINISH: tuple[str, Json] = ("finish", {})
PROPOSE = ("shell", {"command": "worldops propose"})
VIEW = ("view_image", {"path": "training/1.png"})
type Action = tuple[str, Json]


def stream(action: Action, *, full: bool = False) -> httpx2.Response:
    name, args = action
    events: list[Json] = []

    def event(kind: str, **fields: object) -> None:
        events.append({"type": kind, **fields})

    event(
        "message_start",
        message={
            "type": "message",
            "role": "assistant",
            "model": OPUS,
            "id": "msg",
            "content": [],
            "stop_reason": None,
            "stop_sequence": None,
            "usage": {
                "input_tokens": 123,
                "cache_creation_input_tokens": 62_830 if full else 30,
                "cache_read_input_tokens": 47,
                "output_tokens": 1,
            },
        },
    )
    event(
        "content_block_start",
        index=0,
        content_block={"type": "thinking", "thinking": "", "signature": "signed"},
    )
    event("content_block_stop", index=0)
    event(
        "content_block_start",
        index=1,
        content_block={"type": "tool_use", "id": "tool", "name": name, "input": {}},
    )
    event(
        "content_block_delta",
        index=1,
        delta={"type": "input_json_delta", "partial_json": json.dumps(args)},
    )
    event("content_block_stop", index=1)
    event(
        "message_delta",
        delta={"stop_reason": "refusal" if name == "refuse" else "tool_use", "stop_sequence": None},
        usage={"output_tokens": 32_000 if full else 19},
    )
    event("message_stop")
    text = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
    return httpx2.Response(200, headers={"Content-Type": "text/event-stream"}, content=text)


def response(action: Action) -> httpx2.Response:
    name, args = action
    if name == "refuse":
        return httpx2.Response(
            200,
            json={
                "id": "resp",
                "model": ASTRA,
                "object": "response",
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "id": "msg",
                        "role": "assistant",
                        "status": "completed",
                        "content": [{"type": "refusal", "refusal": "declined"}],
                    }
                ],
                "usage": {
                    "input_tokens": 200,
                    "input_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0},
                    "output_tokens": 3,
                    "total_tokens": 203,
                    "output_tokens_details": {"reasoning_tokens": 0},
                },
            },
        )
    return httpx2.Response(
        200,
        json={
            "id": "resp",
            "model": ASTRA,
            "object": "response",
            "status": "completed",
            "output": [
                {"type": "reasoning", "id": "rs", "summary": [], "encrypted_content": "opaque"},
                {
                    "type": "function_call",
                    "name": name,
                    "arguments": json.dumps(args),
                    "call_id": "call",
                    "id": "fc",
                },
            ],
            "usage": {
                "input_tokens": 200,
                "input_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0},
                "output_tokens": 25,
                "total_tokens": 225,
                "output_tokens_details": {"reasoning_tokens": 5},
            },
        },
    )


MACHINE_HOLD = 79_320


def price(provider: str, units: Json) -> int:
    # Mirror the service to check the preflight against the actual reservation.
    if provider == "modal":
        return MACHINE_HOLD if units["coreSeconds"] == 1200 else int(units["coreSeconds"]) * 50
    return int(
        5 * units["cacheWriteTokens"]
        + (4 if provider == "anthropic" else 8) * units["inputTokens"]
        + units["cacheReadTokens"]
        + (20 if provider == "anthropic" else 40) * units["outputTokens"]
    )


class Fakes:
    def __init__(self) -> None:
        self.events: list[str] = []
        self.states: list[Json] = []
        self.attempts: list[Json] = []
        self.bills: dict[str, int] = {}
        self.claim_denied = False
        self.revoked = 0
        self.rotate_on_launch = False
        self.outages: dict[str, list[int]] = {}
        self.failures: list[int | httpx2.Response] = []
        self.retry_after = "0"
        self.count_errors = 0
        self.drop_reply = False
        self.claims = 0
        self.cap = 0
        self.beats: list[Json] = []
        self.reserved: dict[str, Json] = {}
        self.settled: dict[str, Json] = {}
        self.sent: list[Json] = []
        self.counted: list[Json] = []
        self.opus: list[Action] = [FINISH]
        self.astra: list[Action] = [FINISH]
        self.scene, self.run = uuid4(), uuid4()
        self.path = f"/api/v1/scenes/{self.scene}/agent/runs/{self.run}"
        self.commands: list[str] = []
        self.box = MagicMock(object_id="sb-1")
        self.box.exec.aio = self.execute
        self.box.terminate.aio = AsyncMock(side_effect=lambda **kw: self.events.append("terminate"))
        self.judges = 0
        self.version = 1
        self.gains: set[int] = set()
        self.counts: list[int] = []
        self.stop: str | None = None
        self.denied: str | None = None
        self.full = False
        self.hang = False
        self.hang_launch = False

    async def execute(self, *args: str, **kwargs: object) -> SimpleNamespace:
        command = args[4] if args[0] == "bash" else args[-1]
        self.commands.append(command)
        if command == "worldops save":
            self.events.append("save")
        for _ in range(command.count("worldops propose")):
            self.judges += 1
            self.version += int(self.judges in self.gains)

        async def stdout() -> AsyncIterator[bytes]:
            if command == "cat notes.md":
                yield b"Keep the oak tree"
            elif args[0] == "head":
                yield b"\x89PNG\r\n\x1a\nexample"
            else:
                yield b'{"committed":true} fake-place'

        return SimpleNamespace(stdout=stdout(), wait=SimpleNamespace(aio=AsyncMock(return_value=0)))

    def api(self, req: httpx2.Request) -> httpx2.Response:
        path = req.url.path
        key = "fake-service" if path.startswith(self.path + "/") else "fake-place"
        assert req.headers["authorization"] == f"Bearer {key}"
        assert b"Microusd" not in req.content
        route = "settle" if req.method == "PATCH" else path.split("/")[-1]
        if self.outages.get(route):
            status = self.outages[route].pop(0)
            if status == 0:
                raise httpx2.ReadTimeout("lost")
            return httpx2.Response(status, json={"code": "not_ready"})
        if path == self.path + "/claim":
            self.claims += 1
            assert req.method == "POST" and not req.content
            if self.claim_denied:
                return httpx2.Response(409, json={"code": "not_ready"})
            return httpx2.Response(200, json={"placeKey": "fake-place"})
        assert self.claims == 1
        if path == "/api/v1/agent/run":
            assert req.method == "GET" and not req.content
            return httpx2.Response(
                200,
                json={
                    "id": str(self.run),
                    "route": "ours",
                    "status": "running" if self.states else "starting",
                    "reason": None,
                    "capMicrousd": self.cap,
                    "spentMicrousd": sum(self.bills.values()),
                },
            )
        body = json.loads(req.content)
        if path == self.path + "/state":
            assert req.method == "POST"
            self.states.append(body)
            self.events.append("state " + body["status"])
            return httpx2.Response(200, json={"id": str(self.run), "status": body["status"]})
        if path == "/api/v1/mcp":
            name = body["params"]["name"]
            assert name in {"place_summary", "get_feedback"}
            data = {
                "agentEnabled": True,
                "budget": {"reservedCents": self.judges * 10, "proposalCents": 10},
                "currentVersion": {"version": self.version},
                "run": str(self.judges),
            }
            return httpx2.Response(200, json={"result": {"structuredContent": data}})
        if path == "/api/v1/agent/run/beat":
            assert req.method == "POST" and body == {"state": "running"}
            self.beats.append(body)
            if self.revoked:
                return httpx2.Response(self.revoked, json={"code": "no_run"})
            return httpx2.Response(200, json={"stop": bool(self.stop), "reason": self.stop})
        if path == self.path + "/charges" and req.method == "POST":
            assert set(body) == {"id", "kind", "provider", "model", "units"}
            self.attempts.append(body)
            charge = str(UUID(body["id"]))
            amount = price(body["provider"], body["units"])
            if charge in self.reserved:
                assert self.reserved[charge] == body
            else:
                if self.denied and body["kind"] == "model":
                    return httpx2.Response(409, json={"code": self.denied})
                if sum(self.bills.values()) + amount > self.cap:
                    return httpx2.Response(409, json={"code": "cap_reached"})
                self.events.append("reserve " + body["provider"])
                self.reserved[charge] = body
                self.bills[charge] = amount
                if self.drop_reply and body["kind"] == "model":
                    self.drop_reply = False
                    raise httpx2.ReadTimeout("reply lost")
            return httpx2.Response(
                200,
                json={
                    "id": charge,
                    "reservedMicrousd": amount,
                    "leftMicrousd": self.cap - sum(self.bills.values()),
                },
            )
        assert path.startswith(self.path + "/charges/") and req.method == "PATCH"
        charge = str(UUID(path.split("/")[-1]))
        provider = self.reserved[charge]["provider"]
        assert body == {"unknown": True} or set(body) == {"units"}
        if "units" in body:
            self.bills[charge] = price(provider, body["units"])
        self.events.append("settle " + provider)
        self.settled[charge] = body
        return httpx2.Response(204)

    async def provider(self, req: httpx2.Request) -> httpx2.Response:
        body = json.loads(req.content)
        if req.url.path.endswith(("/count_tokens", "/input_tokens")):
            self.counted.append(body)
            if self.count_errors:
                self.count_errors -= 1
                return httpx2.Response(503, json={"error": "down"})
            self.events.append("count")
            return httpx2.Response(
                200,
                json={
                    "input_tokens": self.counts.pop(0) if self.counts else 200,
                    "object": "response.input_tokens",
                },
            )
        self.sent.append(body)
        self.events.append("paid")
        if self.failures:
            failure = self.failures.pop(0)
            if isinstance(failure, httpx2.Response):
                return failure
            if failure == 0:
                raise httpx2.ReadTimeout("provider")
            return httpx2.Response(
                failure, json={"error": "busy"}, headers={"retry-after": self.retry_after}
            )
        if self.hang:
            self.stop = "cancelled"
            await asyncio.Event().wait()
        if not self.opus and body["model"] == OPUS:
            return httpx2.Response(503, json={"error": "down"})
        return (
            stream(self.opus.pop(0), full=self.full)
            if body["model"] == OPUS
            else response(self.astra.pop(0))
        )

    async def start(self, cap: int = 5_000_000) -> str | None:
        self.cap = cap

        async def launch(key: str) -> modal.Sandbox:
            assert key == "fake-place"
            self.events.append("launch")
            if self.rotate_on_launch:
                self.revoked = 401
            if self.hang_launch:
                self.stop = "cancelled"
                await asyncio.Event().wait()
            return cast(modal.Sandbox, self.box)

        def transport() -> httpx2.AsyncClient:
            return httpx2.AsyncClient(transport=httpx2.MockTransport(self.provider))

        async with (
            httpx2.AsyncClient(
                base_url="https://api.test", transport=httpx2.MockTransport(self.api)
            ) as http,
            AsyncAnthropic(
                api_key="fake-ant",
                base_url="https://claude.test",
                max_retries=0,
                http_client=transport(),
            ) as claude,
            AsyncOpenAI(
                api_key="fake-oa",
                base_url="https://openai.test",
                max_retries=0,
                http_client=transport(),
            ) as openai,
        ):
            api = RunAPI(http, self.scene, self.run, "fake-service")
            return await loop.run(api, launch, claude, openai)


def test_count_reserve_stream_settle_then_responses() -> None:
    f = Fakes()
    assert asyncio.run(f.start()) is None, (f.events, f.beats)
    assert f.events == [
        "reserve modal",
        "launch",
        "state running",
        "count",
        "reserve anthropic",
        "paid",
        "settle anthropic",
        "count",
        "reserve openai",
        "paid",
        "settle openai",
        "save",
        "state done",
        "terminate",
        "settle modal",
    ]
    assert f.reserved.keys() == f.settled.keys()
    machine, opus, astra = f.reserved.values()
    assert machine["units"] == {"coreSeconds": 1200, "gibSeconds": 4800}
    assert machine["kind"] == "machine" and machine["model"] is None
    assert opus["units"] == {
        "inputTokens": 0,
        "cacheWriteTokens": 200,
        "cacheReadTokens": 0,
        "outputTokens": 32_000,
    }
    assert astra["units"] == {
        "inputTokens": 200,
        "cacheWriteTokens": 0,
        "cacheReadTokens": 0,
        "outputTokens": 16_000,
    }
    assert opus["model"] == OPUS and astra["model"] == ASTRA
    first, last, elapsed = f.settled.values()
    seconds = elapsed["units"]["coreSeconds"] // 2
    assert elapsed["units"] == {"coreSeconds": 2 * seconds, "gibSeconds": 8 * seconds}
    assert first["units"] == {
        "inputTokens": 123,
        "cacheWriteTokens": 30,
        "cacheReadTokens": 47,
        "outputTokens": 19,
    }
    assert last["units"] == {
        "inputTokens": 200,
        "cacheWriteTokens": 0,
        "cacheReadTokens": 0,
        "outputTokens": 25,
    }
    a, b = f.sent
    assert a["model"] == OPUS and a["stream"] and a["max_tokens"] == 32_000
    assert all(t["eager_input_streaming"] for t in a["tools"])
    assert a["thinking"] == {"type": "adaptive"} and a["output_config"]["effort"] == "high"
    assert a["cache_control"] == a["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert b["model"] == ASTRA and b["max_output_tokens"] == 16_000 and not b["store"]
    assert b["prompt_cache_options"] == {"mode": "explicit"}
    for request, count in zip(f.sent, f.counted, strict=True):
        assert all(request[k] == v for k, v in count.items())
        assert {t["name"] for t in request["tools"]} == {"shell", "view_image", "finish"}
    assert a["service_tier"] == "standard_only" and b["service_tier"] == "default"
    assert f.states == [{"status": "running", "sandboxId": "sb-1"}, {"status": "done"}]
    f.box.terminate.aio.assert_awaited_once_with(wait=True)


def test_append_only_history_and_same_workspace() -> None:
    f = Fakes()
    f.opus = [PROPOSE, VIEW, FINISH]
    f.astra = [VIEW, PROPOSE, FINISH]
    f.gains = {2}
    assert asyncio.run(f.start()) is None
    a, b, c, d, e, g = f.sent
    for prev, current in ((a, b), (b, c)):
        for field in ["system", "tools", "thinking", "output_config"]:
            assert prev[field] == current[field]
        assert current["messages"][:-2] == prev["messages"]
        assert current["messages"][-2]["content"][0]["signature"] == "signed"
        assert current["messages"][-1]["content"][0]["tool_use_id"] == "tool"
    assert "fake-place" not in json.dumps(f.sent)
    assert c["messages"][-1]["content"][0]["content"][0]["source"]["media_type"] == "image/png"
    assert ".\n" in d["input"][0]["content"] and "Keep the oak tree" in d["input"][0]["content"]
    assert g["input"][: len(e["input"])] == e["input"]
    assert e["input"][1]["encrypted_content"] == "opaque"
    assert e["input"][-1]["output"][0]["image_url"].startswith("data:image/png;base64,")
    assert f.commands == [
        "worldops propose",
        "training/1.png",
        "cat notes.md",
        "training/1.png",
        "worldops propose",
        "worldops save",
    ]


def test_compaction_starts_over_and_recounts() -> None:
    f = Fakes()
    f.counts = [200, 150_000, 150_025, 201, 200]
    f.opus = [VIEW, ("shell", {"command": "echo oak > notes.md"}), FINISH]
    assert asyncio.run(f.start()) is None
    assert loop.COMPACT_AT == 150_000
    assert "image/png" in json.dumps(f.counted[1])
    assert f.sent[1]["messages"][:-1] == f.counted[1]["messages"]
    assert "notes.md" in f.sent[1]["messages"][-1]["content"]
    fresh = f.sent[2]["messages"]
    assert len(fresh) == 1 and "Keep the oak tree" in fresh[0]["content"]
    assert f.commands[:3] == ["training/1.png", "echo oak > notes.md", "cat notes.md"]
    assert f.counted[3]["messages"] == fresh
    assert list(f.reserved.values())[3]["units"]["cacheWriteTokens"] == 201


def test_gain_resets_streak_and_astra_starts_fresh() -> None:
    f = Fakes()
    f.gains = {3}
    f.opus = [PROPOSE] * 6 + [FINISH]
    f.astra = [PROPOSE, PROPOSE, FINISH]
    assert asyncio.run(f.start()) is None
    assert f.opus == [FINISH] and f.astra == [] and f.judges == 8


def test_three_astra_misses_end_its_stage() -> None:
    f = Fakes()
    f.opus = [PROPOSE, PROPOSE, FINISH]
    f.astra = [PROPOSE] * 3 + [FINISH]
    assert asyncio.run(f.start()) == "no_gain"
    assert f.judges == 5 and f.astra == [FINISH]
    assert f.states[-1] == {"status": "done", "reason": "no_gain"}


@pytest.mark.parametrize("reason", ["agent_disabled", "cancelled"])
def test_stopped_before_start(reason: str) -> None:
    f = Fakes()
    f.stop = reason
    assert asyncio.run(f.start()) == reason
    assert f.events == ["state cancelled"]


@pytest.mark.parametrize("reason", ["daily_cap", "cap_reached"])
def test_reservation_denied(reason: str) -> None:
    f = Fakes()
    f.denied = reason
    assert asyncio.run(f.start()) == reason
    assert f.states[-1]["reason"] == reason
    assert not f.sent
    f.box.terminate.aio.assert_awaited_once_with(wait=True)


def test_astra_cannot_borrow_unused_budget() -> None:
    f = Fakes()
    f.counts = [200, 60_000]
    assert asyncio.run(f.start(cap=MACHINE_HOLD + 2_000_000)) == "cap_reached"
    assert [r["model"] for r in f.sent] == [OPUS]
    assert len(f.attempts) == 2


def test_unknown_model_is_unpriced() -> None:
    with pytest.raises(ValueError):
        worst_case("other", 10, 20)


def test_refusal_settled_with_no_tools_or_handoff() -> None:
    f = Fakes()
    f.opus = [("refuse", {})]
    assert asyncio.run(f.start()) == "refusal"
    assert f.commands == ["worldops save"] and f.reserved.keys() == f.settled.keys()
    assert f.states[-1] == {"status": "failed", "reason": "refusal"}


def test_astra_refusal_keeps_its_reason_and_settles_usage() -> None:
    f = Fakes()
    f.astra = [("refuse", {})]
    assert asyncio.run(f.start()) == "refusal"
    assert f.states[-1] == {"status": "failed", "reason": "refusal"}
    assert f.reserved.keys() == f.settled.keys()
    assert list(f.settled.values())[1]["units"]["outputTokens"] == 3


@pytest.mark.parametrize("status", [429, 529, 500, 503, 0])
def test_provider_retry_has_new_reservation(status: int, clock: Clock) -> None:
    f = Fakes()
    f.failures = [status]
    f.retry_after = "37"
    assert asyncio.run(f.start()) is None
    assert len(f.sent) == 3 and f.sent[0] == f.sent[1]
    assert clock.waits == [37 if status else 1]
    assert f.attempts[1]["id"] != f.attempts[2]["id"]
    first = list(f.settled.values())[0]
    if status in (429, 529):
        assert not any(first["units"].values())
    else:
        assert first == {"unknown": True}


def test_no_retry_on_bad_request(clock: Clock) -> None:
    f = Fakes()
    f.failures = [400]
    assert asyncio.run(f.start()) == "provider_error"
    assert len(f.sent) == 1 and not clock.waits


def test_provider_backoff_expires(clock: Clock) -> None:
    f = Fakes()
    f.failures = [429] * 100
    assert asyncio.run(f.start()) == "provider_error"
    assert clock.time == 600 and max(clock.waits) <= 30
    assert len(f.sent) == len(clock.waits)


def test_retry_token_count_without_charging(clock: Clock) -> None:
    f = Fakes()
    f.count_errors = 2
    assert asyncio.run(f.start()) is None
    assert clock.waits == [1, 2] and len(f.reserved) == 3


def test_cancel_mid_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(loop, "BEAT_SECONDS", 0.01)
    f = Fakes()
    f.hang = True
    assert asyncio.run(asyncio.wait_for(f.start(), 2)) == "cancelled"
    assert list(f.settled.values())[0] == {"unknown": True}
    assert f.events.index("state cancelled") < f.events.index("terminate")
    f.box.terminate.aio.assert_awaited_once_with(wait=True)


def test_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    assert LIMIT == 90 * 60
    monkeypatch.setattr(loop, "timeout", lambda seconds: asyncio.timeout(0.1))
    f = Fakes()
    f.hang = True
    assert asyncio.run(f.start()) == "max_age"
    f.box.terminate.aio.assert_awaited_once_with(wait=True)


def test_cancel_while_launching(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(loop, "BEAT_SECONDS", 0.01)
    f = Fakes()
    f.hang_launch = True
    assert asyncio.run(asyncio.wait_for(f.start(), 1)) == "cancelled"
    assert f.beats[:2] == [{"state": "running"}] * 2
    assert not f.sent and list(f.settled.values()) == [{"unknown": True}]


def test_two_misses_in_one_shell_continue() -> None:
    f = Fakes()
    f.opus = [("shell", {"command": "worldops propose; worldops propose"}), FINISH]
    assert asyncio.run(f.start()) is None
    assert len(f.sent) == 3


def test_cap_too_small_to_build_stops_before_paid_work() -> None:
    f = Fakes()
    assert asyncio.run(f.start(cap=MACHINE_HOLD - 1)) == "cap_reached"
    assert f.events == ["state done"]
    assert f.states[-1]["reason"] == "cap_reached"


def test_opus_exhaustion_preserves_astra_share() -> None:
    f = Fakes()
    # Make the next count too big for the remaining Opus allowance.
    f.opus = [VIEW, FINISH]
    f.full = True
    f.counts = [63_000, 149_999, 200]
    assert asyncio.run(f.start(cap=MACHINE_HOLD + 2_180_000)) == "cap_reached"
    assert [r["model"] for r in f.sent] == [OPUS, ASTRA]


def test_duplicate_dispatch_cannot_end_the_winning_run() -> None:
    f = Fakes()
    f.claim_denied = True
    assert asyncio.run(f.start()) == "machine_lost"
    assert f.claims == 1 and not f.events and not f.beats


def test_retry_only_the_reservation_with_the_same_id() -> None:
    f = Fakes()
    f.drop_reply = True
    assert asyncio.run(f.start()) is None
    assert len(f.attempts) == 4 and f.attempts[1] == f.attempts[2]
    assert len(f.reserved) == len(f.settled) == 3
    assert len(f.sent) == 2


@pytest.mark.parametrize("status", [401, 403, 404])
def test_revoked_or_unbound_key_does_not_end_a_replacement(status: int) -> None:
    f = Fakes()
    f.revoked = status
    assert asyncio.run(f.start()) == "cancelled"
    assert not f.events and not f.states


def test_revoked_during_launch_cannot_publish_a_stale_sandbox() -> None:
    f = Fakes()
    f.rotate_on_launch = True
    assert asyncio.run(f.start()) == "cancelled"
    assert f.states == [] and not f.sent
    f.box.terminate.aio.assert_awaited_once_with(wait=True)


def test_actual_usage_can_exceed_the_reservation() -> None:
    f = Fakes()
    f.counts = [1, 1]
    f.full = True
    assert asyncio.run(f.start()) is None
    opus = list(f.reserved.values())[1]
    assert f.bills[opus["id"]] > price("anthropic", opus["units"])
    astra = list(f.reserved.values())[-1]
    assert astra["units"]["inputTokens"] == 1
    assert f.settled[astra["id"]]["units"]["inputTokens"] == 200


@pytest.mark.parametrize("route", ["claim", "beat", "state", "run", "charges", "settle", "mcp"])
def test_restart_recovers_every_api_request(route: str, clock: Clock) -> None:
    f = Fakes()
    f.outages[route] = [0, 502, 503, 504] * 4
    assert asyncio.run(f.start()) is None
    assert 240 < clock.time < 900 and max(clock.waits) <= 30
    assert len(f.sent) == 2


def test_api_outage_expires(clock: Clock) -> None:
    f = Fakes()
    f.outages["claim"] = [503] * 100
    assert asyncio.run(f.start()) == "machine_lost"
    assert clock.time == 900 and max(clock.waits) == 30 and not f.events


def test_lost_claim_then_conflict_waits_for_sweeper(clock: Clock) -> None:
    f = Fakes()
    f.outages["claim"] = [0, 409]
    assert asyncio.run(f.start()) == "machine_lost"
    assert clock.waits == [1] and not f.events


def test_eight_thousand_fallback_checked_before_reserving() -> None:
    f = Fakes()
    f.counts = [200, 200]
    assert asyncio.run(f.start(cap=MACHINE_HOLD + 600_000)) == "cap_reached"
    assert len(f.attempts) == 2 and f.sent[0]["max_tokens"] == 8000
    g = Fakes()
    assert asyncio.run(g.start(cap=MACHINE_HOLD + 2_500_000)) is None
    assert g.sent[1]["max_output_tokens"] == 8000
    h = Fakes()
    assert asyncio.run(h.start(cap=MACHINE_HOLD + 100_000)) == "cap_reached"
    assert len(h.attempts) == 1 and not h.sent


def test_stream_drop_never_executes_partial_tool(clock: Clock) -> None:
    f = Fakes()
    body = stream(PROPOSE).content.split(b"event: message_stop")[0]
    f.failures = [httpx2.Response(200, headers={"Content-Type": "text/event-stream"}, content=body)]
    assert asyncio.run(f.start()) is None
    assert not f.judges and clock.waits == [1]
    assert list(f.settled.values())[0] == {"unknown": True}


@pytest.mark.parametrize("model", [OPUS, ASTRA])
def test_truncation_never_executes_tools_and_keeps_prefix(model: str) -> None:
    f = Fakes()
    if model == OPUS:
        raw = stream(PROPOSE).content.replace(
            b'"stop_reason": "tool_use"', b'"stop_reason": "max_tokens"'
        )
        f.failures = [
            stream(VIEW),
            httpx2.Response(200, headers={"Content-Type": "text/event-stream"}, content=raw),
        ]
        field = "messages"
    else:
        data = response(PROPOSE).json()
        data.update(status="incomplete", incomplete_details={"reason": "max_output_tokens"})
        f.failures = [stream(FINISH), response(VIEW), httpx2.Response(200, json=data)]
        field = "input"
    assert asyncio.run(f.start()) is None
    requests = [r[field] for r in f.sent if r["model"] == model]
    assert len(requests) == 3 and not f.judges
    assert requests[-1][: len(requests[1])] == requests[1]
    assert "worldops propose" not in json.dumps(requests[-1])


@pytest.mark.parametrize(
    "invalid", [{"command": "worldops propose", "extra": 1}, {"command": 23}, {}]
)
def test_bad_tool_input_rejected_before_execution(invalid: Json) -> None:
    f = Fakes()
    f.opus = [("shell", invalid), FINISH]
    assert asyncio.run(f.start()) is None
    assert not f.judges and "Invalid" in json.dumps(f.sent[1])


def test_final_save_precedes_terminal_state() -> None:
    f = Fakes()
    assert asyncio.run(f.start()) is None
    assert f.events.index("save") < f.events.index("state done") < f.events.index("terminate")


@pytest.mark.parametrize("end", [559.5, 600.0, 617.1, 1245.1, 5400.0])
def test_meter_reserves_ahead_and_bills_each_second_once(clock: Clock, end: float) -> None:
    import math

    from runner.machine import Meter

    f = Fakes()
    f.cap = 5_000_000

    async def scenario() -> None:
        async with httpx2.AsyncClient(
            base_url="https://api.test", transport=httpx2.MockTransport(f.api)
        ) as http:
            api = RunAPI(http, f.scene, f.run, "fake-service")
            await api.claim()
            meter = await Meter.begin(api)
            assert len(f.reserved) == 1
            for t in range(15, int(end) + 1, 15):
                clock.time = t
                await meter.update()
                if t == 525:
                    assert len(f.reserved) == 1
                if t == 555:
                    assert len(f.reserved) == 2 and not f.settled
                if t == 600:
                    assert len(f.settled) == 1
            clock.time = end
            await meter.close(cast(modal.Sandbox, f.box))

    asyncio.run(scenario())
    assert f.reserved.keys() == f.settled.keys()
    assert len(f.reserved) <= 9
    for entry in f.reserved.values():
        assert entry["units"] == {"coreSeconds": 1200, "gibSeconds": 4800}
    assert sum(c["units"]["coreSeconds"] for c in f.settled.values()) == 2 * math.ceil(end)
    assert sum(c["units"]["gibSeconds"] for c in f.settled.values()) == 8 * math.ceil(end)


def test_partial_json_never_becomes_a_valid_shell_command() -> None:
    f = Fakes()
    raw = stream(PROPOSE).content
    partial = json.dumps(PROPOSE[1])[:-1]
    raw = raw.replace(json.dumps(partial + "}").encode(), json.dumps(partial).encode())
    f.failures = [httpx2.Response(200, headers={"Content-Type": "text/event-stream"}, content=raw)]
    assert asyncio.run(f.start()) is None
    assert not f.judges and "Invalid" in json.dumps(f.sent[1])


def test_astra_retry_after_uses_new_charge(clock: Clock) -> None:
    f = Fakes()
    f.failures = [stream(FINISH), 429]
    f.retry_after = "41"
    assert asyncio.run(f.start()) is None
    assert clock.waits == [41]
    assert [r["model"] for r in f.sent] == [OPUS, ASTRA, ASTRA]
    assert len(f.settled) == 4


def test_astra_compacts_with_images_and_a_notes_turn() -> None:
    f = Fakes()
    f.counts = [100, 200, 150_000, 150_021, 201]
    f.astra = [VIEW, ("shell", {"command": "echo maple > notes.md"}), FINISH]
    assert asyncio.run(f.start(cap=15_000_000)) is None
    assert "image/png" in json.dumps(f.counted[2])
    assert f.sent[2]["input"][:-1] == f.counted[2]["input"]
    assert "notes.md" in f.sent[2]["input"][-1]["content"]
    assert len(f.sent[3]["input"]) == 1
    assert f.commands[-3:] == ["echo maple > notes.md", "cat notes.md", "worldops save"]


def test_notes_are_separate_from_both_goals() -> None:
    from runner.providers import BUILD, TOUCH, Astra, Opus

    opus = Opus(MagicMock(), "notes")
    astra = Astra(MagicMock(), "notes")
    assert opus.history[0]["content"] == BUILD + "\n\nnotes"
    assert astra.history[0]["content"] == TOUCH + "\n\nnotes"


def test_slice_renewal_during_api_restart(clock: Clock) -> None:
    from runner.machine import Meter

    f = Fakes()
    f.cap = 5_000_000

    async def scenario() -> None:
        async with httpx2.AsyncClient(
            base_url="https://api.test", transport=httpx2.MockTransport(f.api)
        ) as http:
            api = RunAPI(http, f.scene, f.run, "fake-service")
            await api.claim()
            meter = await Meter.begin(api)
            clock.time = 540
            f.outages["charges"] = [503] * 18
            await meter.update()
            assert 900 < clock.time < 1200
            assert list(f.settled.values()) == [
                {"units": {"coreSeconds": 1200, "gibSeconds": 4800}}
            ]
            await meter.close(cast(modal.Sandbox, f.box))

    asyncio.run(scenario())
    assert len(f.reserved) == len(f.settled) == 2
    assert sum(s["units"]["coreSeconds"] for s in f.settled.values()) == clock.time * 2


def test_provider_window_resets_after_success(clock: Clock) -> None:
    f = Fakes()
    f.retry_after = "400"
    f.failures = [429, stream(VIEW), 529]
    assert asyncio.run(f.start()) is None
    assert clock.waits == [400, 400] and len(f.sent) == 5


def test_expired_provider_retry_does_not_create_charge(clock: Clock) -> None:
    f = Fakes()
    f.retry_after = "700"
    f.failures = [429]
    assert asyncio.run(f.start()) == "provider_error"
    assert clock.time == 600 and len(f.reserved) == 2


def test_timeout_and_partial_stream_are_not_free() -> None:
    f = Fakes()
    raw = stream(PROPOSE).content.split(b"event: message_delta")[0] + (
        b'event: error\ndata: {"type":"error","error":{"type":"overloaded_error"}}\n\n'
    )
    f.failures = [httpx2.Response(200, headers={"Content-Type": "text/event-stream"}, content=raw)]
    assert asyncio.run(f.start()) is None
    assert list(f.settled.values())[0] == {"unknown": True}
    assert not f.judges


def test_shutdown_during_slice_retry_settles_only_live_seconds(clock: Clock) -> None:
    from runner.machine import Meter

    f = Fakes()
    f.cap = 5_000_000

    async def scenario() -> None:
        async with httpx2.AsyncClient(
            base_url="https://api.test", transport=httpx2.MockTransport(f.api)
        ) as http:
            api = RunAPI(http, f.scene, f.run, "fake-service")
            await api.claim()
            meter = await Meter.begin(api)
            clock.time = 540
            f.outages["charges"] = [503] * 16
            task = asyncio.create_task(meter.update())
            await asyncio.wait_for(clock.waiting.wait(), 1)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            end = clock.time
            await meter.close(cast(modal.Sandbox, f.box))
            assert sum(s["units"]["coreSeconds"] for s in f.settled.values()) == end * 2

    asyncio.run(scenario())
    assert len(f.settled) == len(f.reserved) == 2
    assert list(f.settled.values())[-1]["units"] == {"coreSeconds": 0, "gibSeconds": 0}


@pytest.mark.parametrize("model", [OPUS, ASTRA])
def test_continuation_keeps_reasoning_and_text(model: str) -> None:
    f = Fakes()
    if model == OPUS:
        raw = stream(VIEW).content
        start = raw.index(b"event: content_block_start", raw.index(b"event: content_block_stop"))
        end = raw.index(b"event: message_delta")
        raw = (
            raw[:start]
            + (
                b'event: content_block_start\ndata: {"type":"content_block_start","index":1,'
                b'"content_block":{"type":"text","text":"working on the oak"}}\n\n'
                b'event: content_block_stop\ndata: {"type":"content_block_stop","index":1}\n\n'
            )
            + raw[end:].replace(b'"stop_reason": "tool_use"', b'"stop_reason": "max_tokens"')
        )
        f.failures = [
            httpx2.Response(200, headers={"Content-Type": "text/event-stream"}, content=raw)
        ]
        field, signature = "messages", "signed"
    else:
        data = response(VIEW).json()
        data.update(status="incomplete", incomplete_details={"reason": "max_output_tokens"})
        data["output"][1] = {
            "type": "message",
            "id": "msg",
            "status": "incomplete",
            "role": "assistant",
            "content": [{"type": "output_text", "text": "working on the oak", "annotations": []}],
        }
        f.failures = [stream(FINISH), httpx2.Response(200, json=data)]
        field, signature = "input", "opaque"
    assert asyncio.run(f.start()) is None
    first, second = [r[field] for r in f.sent if r["model"] == model]
    assert second[: len(first)] == first
    assert signature in json.dumps(second) and "working on the oak" in json.dumps(second)
    assert second[-1]["role"] == "user" and "Continue" in second[-1]["content"]


@pytest.mark.parametrize("wire", ["", None])
def test_finish_without_arguments_ends_the_stage(wire: str | None) -> None:
    # The wire carries no JSON for a tool without arguments, not "{}".
    f = Fakes()
    raw = stream(FINISH).content
    delta = b'"partial_json": "{}"'
    assert delta in raw
    if wire is None:
        lines = raw.split(b"\n\n")
        raw = b"\n\n".join(line for line in lines if delta not in line)
    else:
        raw = raw.replace(delta, b'"partial_json": ""')
    f.failures = [httpx2.Response(200, headers={"Content-Type": "text/event-stream"}, content=raw)]
    assert asyncio.run(f.start()) is None
    assert [r["model"] for r in f.sent] == [OPUS, ASTRA]


def test_thinking_cut_off_at_the_limit_is_not_replayed() -> None:
    # Its signature arrives last, so the API would refuse an unfinished block.
    from anthropic.types import Message

    from runner.providers import CONTINUE, Opus

    model = Opus(MagicMock())
    before = model.history
    model.reply = Message.model_validate(
        {
            "id": "msg",
            "type": "message",
            "role": "assistant",
            "model": OPUS,
            "content": [{"type": "thinking", "thinking": "", "signature": ""}],
            "stop_reason": "max_tokens",
            "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 8000},
        }
    )
    assert model.truncated()
    assert model.history == (*before, {"role": "user", "content": CONTINUE})


def test_a_long_answer_uses_up_no_retry_time(clock: Clock, monkeypatch: pytest.MonkeyPatch) -> None:
    from runner.providers import Opus

    f = Fakes()
    f.failures = [500]
    send = Opus.send

    async def slow(self: Opus, limit: int) -> object:
        clock.time += 11 * 60
        return await send(self, limit)

    monkeypatch.setattr(Opus, "send", slow)
    assert asyncio.run(f.start()) is None
