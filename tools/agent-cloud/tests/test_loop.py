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

from runner import loop
from runner.api import Json, RunAPI
from runner.money import ASTRA, LIMIT, OPUS, worst_case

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
        usage={"output_tokens": 8192 if full else 19},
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


MACHINE_HOLD = 700_000


def price(provider: str, units: Json) -> int:
    # Deliberately synthetic rates. Only the mock API knows them.
    if provider == "modal":
        return MACHINE_HOLD if units["coreSeconds"] == 10_800 else int(units["coreSeconds"]) * 50
    return int(
        5 * units["cacheWriteTokens"]
        + 8 * units["inputTokens"]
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
        "state done",
        "terminate",
        "settle modal",
    ]
    assert f.reserved.keys() == f.settled.keys()
    machine, opus, astra = f.reserved.values()
    assert machine["units"] == {"coreSeconds": 10_800, "gibSeconds": 43_200}
    assert machine["kind"] == "machine" and machine["model"] is None
    assert opus["units"] == {
        "inputTokens": 0,
        "cacheWriteTokens": 200,
        "cacheReadTokens": 0,
        "outputTokens": 8192,
    }
    assert astra["units"] == {
        "inputTokens": 200,
        "cacheWriteTokens": 0,
        "cacheReadTokens": 0,
        "outputTokens": 4096,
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
    assert a["model"] == OPUS and a["stream"] and a["max_tokens"] == 8192
    assert a["thinking"] == {"type": "adaptive"} and a["output_config"]["effort"] == "high"
    assert a["cache_control"] == a["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert b["model"] == ASTRA and b["max_output_tokens"] == 4096 and not b["store"]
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
    assert "Keep the oak tree" in d["input"][0]["content"]
    assert g["input"][: len(e["input"])] == e["input"]
    assert e["input"][1]["encrypted_content"] == "opaque"
    assert e["input"][-1]["output"][0]["image_url"].startswith("data:image/png;base64,")
    assert f.commands == [
        "worldops propose",
        "training/1.png",
        "cat notes.md",
        "training/1.png",
        "worldops propose",
    ]


def test_compaction_starts_over_and_recounts() -> None:
    f = Fakes()
    f.counts = [200, loop.COMPACT_AT, 201, 200]
    f.opus = [VIEW, FINISH]
    assert asyncio.run(f.start()) is None
    assert len(f.counted[1]["messages"]) == 3
    fresh = f.sent[1]["messages"]
    assert len(fresh) == 1 and "Keep the oak tree" in fresh[0]["content"]
    assert f.counted[2]["messages"] == fresh
    assert list(f.reserved.values())[2]["units"]["cacheWriteTokens"] == 201


def test_judge_results_span_both_models_and_ignore_shell_claims() -> None:
    f = Fakes()
    f.gains = {2}
    f.opus = [PROPOSE, PROPOSE, PROPOSE, ("shell", {"command": "ls"}), FINISH]
    f.astra = [PROPOSE, FINISH]
    assert asyncio.run(f.start()) == "no_gain"
    assert f.judges == 4 and f.astra == [FINISH]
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
    assert asyncio.run(f.start()) == "cap_reached"
    assert not f.sent
    f.box.terminate.aio.assert_awaited_once_with(wait=True)


def test_astra_cannot_borrow_unused_budget() -> None:
    f = Fakes()
    f.counts = [200, 60_000]
    assert asyncio.run(f.start(cap=MACHINE_HOLD + 2_000_000)) == "cap_reached"
    assert [r["model"] for r in f.sent] == [OPUS]
    assert all(n == 0 for n in list(f.settled.values())[1]["units"].values())


def test_unknown_model_is_unpriced() -> None:
    with pytest.raises(ValueError):
        worst_case("other", 10, 20)


def test_refusal_settled_with_no_tools_or_handoff() -> None:
    f = Fakes()
    f.opus = [("refuse", {})]
    assert asyncio.run(f.start()) == "refusal"
    assert not f.commands and f.reserved.keys() == f.settled.keys()
    assert f.states[-1] == {"status": "failed", "reason": "refusal"}


def test_astra_refusal_keeps_its_reason_and_settles_usage() -> None:
    f = Fakes()
    f.astra = [("refuse", {})]
    assert asyncio.run(f.start()) == "refusal"
    assert f.states[-1] == {"status": "failed", "reason": "refusal"}
    assert f.reserved.keys() == f.settled.keys()
    assert list(f.settled.values())[1]["units"]["outputTokens"] == 3


def test_lost_provider_response_is_never_retried_or_released() -> None:
    f = Fakes()
    f.opus = []
    assert asyncio.run(f.start()) == "provider_error"
    assert (
        len(f.sent) == 1
        and len(f.reserved) == 2
        and list(f.settled.values())[0] == {"unknown": True}
    )
    assert f.events[-1] == "settle modal"
    assert f.states[-1] == {"status": "failed", "reason": "provider_error"}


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


def test_two_misses_in_one_shell() -> None:
    f = Fakes()
    f.opus = [("shell", {"command": "worldops propose; worldops propose"}), FINISH]
    assert asyncio.run(f.start()) == "no_gain"
    assert len(f.sent) == 1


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
    f.counts = [63_000, 63_999, 200]
    assert asyncio.run(f.start(cap=MACHINE_HOLD + 1_110_000)) == "cap_reached"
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


@pytest.mark.parametrize("status", [401, 404])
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
