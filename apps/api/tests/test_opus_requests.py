"""Every hosted Claude call, checked on the wire against what Claude Opus 5.6 refuses.

The real SDK runs over a fake transport that answers 400 to the options Opus 5.6 rejects
(platform.claude.com migration guides for Opus 5.5 and 5.6), so a call site that sends one
fails here and not in production. No request leaves the machine.
"""

import asyncio
import json
from collections.abc import Callable
from typing import Any

import anthropic
import httpx2 as httpx  # the SDK's own client
import pytest

from app.config import Settings
from app.research.model import ClaudeResearchModel
from app.research.search import ClaudeResearchSearch
from app.schemas.agent import PlanDraftRequest, PlannerMachine, PlannerZone
from app.schemas.geojson import Polygon
from app.schemas.land import BoundarySource
from app.schemas.land_selection import LandCandidate, SelectionInstruction
from app.services.ask_reasoner import Reasoner, ToolModel
from app.services.errors import InvalidInputError
from app.services.land_selection import interpret
from app.services.planner import ClaudePlanner, PlannerError
from tests.test_ask import REQUEST, Analysis, collect
from tests.test_land import BODY

MODEL = "claude-opus-5-6"
PLAN = {
    "title": "Mow",
    "objective": "Mow Z-14",
    "zone_ids": ["Z-14"],
    "machine_ids": ["TR-04"],
    "cadence": "once",
    "start_date": "2026-09-18",
    "end_date": None,
    "estimated_acres": 1,
    "estimated_machine_hours": 1,
    "estimated_calendar_days": 1,
    "steps": [],
    "assumptions": [],
    "risks": [],
    "questions": [],
    "clarifications": [],
}
SELECTION = {"candidateIds": ["parcel"], "operation": "select", "explanation": "The parcel."}
DECISION = {"progress": "Done", "action": {"kind": "complete", "summary": "Nothing found"}}


def keywords(schema: Any) -> set[str]:
    if isinstance(schema, list):
        return set().union(*map(keywords, schema)) if schema else set()
    if not isinstance(schema, dict):
        return set()
    names = {k for k in schema if k not in ("properties", "$defs")}
    for key, value in schema.items():
        inner = value.values() if key in ("properties", "$defs") else [value]
        names |= set().union(*map(keywords, inner)) if inner else set()
    return names


def rejected(body: dict[str, Any]) -> str | None:
    """Why Opus 5.6 would answer 400, or None."""
    thinking = body.get("thinking")
    if thinking is not None and thinking.get("type") != "adaptive":
        return f"thinking {thinking}"
    for name in ("temperature", "top_p", "top_k", "speed"):
        if name in body:
            return name
    if body.get("tool_choice", {}).get("type") in ("any", "tool"):
        return "forced tool_choice"
    if body["messages"][-1]["role"] == "assistant":
        return "prefill"
    schemas = [t["input_schema"] for t in body.get("tools", []) if "input_schema" in t]
    schemas.append(body.get("output_config", {}).get("format", {}).get("schema"))
    if "nullable" in keywords(schemas):
        return "nullable"
    return None


@pytest.mark.parametrize(
    "extra",
    [
        {"thinking": {"type": "disabled"}},
        {"thinking": {"type": "enabled", "budget_tokens": 1024}},
        {"temperature": 0},
        {"tool_choice": {"type": "tool", "name": "x"}},
        {"tool_choice": {"type": "any"}},
        {"messages": [{"role": "assistant", "content": "{"}]},
        {"output_config": {"format": {"schema": {"properties": {"a": {"nullable": True}}}}}},
    ],
)
def test_the_fake_api_refuses_what_opus_refuses(extra: dict[str, Any]) -> None:
    fine: dict[str, Any] = {"messages": [{"role": "user", "content": "hi"}]}
    assert rejected(fine) is None
    assert rejected({**fine, **extra})


class Api:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.bodies: list[dict[str, Any]] = []
        self.answers: list[dict[str, Any]] = []
        real, real_async = anthropic.Anthropic, anthropic.AsyncAnthropic
        transport = httpx.MockTransport(self.handle)
        monkeypatch.setattr(
            anthropic,
            "Anthropic",
            lambda **k: real(**k, http_client=httpx.Client(transport=transport)),
        )
        monkeypatch.setattr(
            anthropic,
            "AsyncAnthropic",
            lambda **k: real_async(**k, http_client=httpx.AsyncClient(transport=transport)),
        )

    def text(self, value: Any, stop: str = "end_turn") -> None:
        text = value if isinstance(value, str) else json.dumps(value)
        self.blocks([{"type": "text", "text": text}], stop)

    def blocks(self, blocks: list[dict[str, Any]], stop: str) -> None:
        # Opus 5.6 opens with a thinking block whose text is empty by default.
        first = {"type": "thinking", "thinking": "", "signature": "sig"}
        self.answers.append({"content": [first, *blocks], "stop_reason": stop})

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.bodies.append(body)
        if why := rejected(body):
            error = {"type": "invalid_request_error", "message": why}
            return httpx.Response(400, json={"type": "error", "error": error})
        return httpx.Response(
            200,
            json={
                "id": "msg",
                "type": "message",
                "role": "assistant",
                "model": body["model"],
                "stop_sequence": None,
                "usage": {"input_tokens": 1, "output_tokens": 1},
                **self.answers.pop(0),
            },
        )


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> Api:
    monkeypatch.delenv("ANTHROPIC_MODEL", raising=False)
    monkeypatch.delenv("ASK_MODEL", raising=False)
    return Api(monkeypatch)


SETTINGS = {"anthropic_api_key": "fixture-key", "_env_file": None}


def settings() -> Settings:
    return Settings(**SETTINGS)  # type: ignore[arg-type]


def plan() -> Any:
    return ClaudePlanner(settings()).draft(
        PlanDraftRequest(
            goal="Mow Z-14",
            project_name="Ranch",
            zones=[PlannerZone(id="Z-14", name="Bench", acres=1, task="Mow", progress_pct=0)],
            machines=[
                PlannerMachine(id="TR-04", name="Mower", status="idle", battery_pct=90, task="")
            ],
        )
    )


def select() -> Any:
    candidate = LandCandidate(
        id="parcel",
        label="Parcel",
        geometry=Polygon.model_validate(BODY["boundary"]),
        source=BoundarySource(method="parcel", label="Parcel"),
        distance_m=0,
    )
    return interpret(
        SelectionInstruction(instruction="the piece by the old barn", candidates=[candidate]),
        settings(),
    )


def decide() -> Any:
    return ClaudeResearchModel(settings()).decide("context", 4096)


@pytest.mark.parametrize(
    ("call", "answer", "effort"),
    [(plan, PLAN, "medium"), (select, SELECTION, "low"), (decide, DECISION, "low")],
)
def test_structured_calls_are_accepted(
    api: Api, call: Callable[[], Any], answer: dict[str, Any], effort: str
) -> None:
    api.text(answer)
    call()
    [body] = api.bodies
    assert body["model"] == MODEL
    # The default moved from high to medium, so every call names its own.
    assert body["output_config"]["effort"] == effort
    assert body["output_config"]["format"]["type"] == "json_schema"


@pytest.mark.parametrize("stop", ["schema_enforcement_failed", "max_tokens", "refusal"])
@pytest.mark.parametrize("text", ['{"title": "Mo', None])
@pytest.mark.parametrize(
    ("call", "answer", "error"),
    [
        (plan, PLAN, PlannerError),
        (select, SELECTION, InvalidInputError),
        (decide, DECISION, ValueError),
    ],
)
def test_an_answer_that_did_not_finish_is_never_used(
    api: Api, call: Callable[[], Any], answer: Any, error: type[Exception], text: Any, stop: str
) -> None:
    """Even when what arrived parses: these stop reasons mean the schema was not kept."""
    api.text(text or answer, stop)
    with pytest.raises(error):
        call()


def test_search_is_accepted(api: Api) -> None:
    api.text("Nothing found.")
    ClaudeResearchSearch(settings()).search("parcel history", (0, 0, 1, 1), 2000, 2, [])
    assert api.bodies[0]["model"] == MODEL
    assert api.bodies[0]["output_config"] == {"effort": "low"}


TOOL: dict[str, Any] = {
    "type": "tool_use",
    "id": "call-1",
    "name": "count_measure",
    "input": {"prompt": "plant"},
}


def ask(api: Api) -> Any:
    from app.schemas.ask import AskRequest

    reasoner = Reasoner(ToolModel(settings()), Analysis())
    return collect(reasoner.answer(AskRequest.model_validate(REQUEST), [], None))


def test_ask_only_ever_appends_to_its_history(api: Api) -> None:
    """Opus 5.6 answers 400 when a thinking block returns after an edit to anything before
    it: system, tools and earlier messages must be the same bytes, the block included."""
    api.blocks([TOOL], "tool_use")
    api.text("One tree.")
    ask(api)
    first, second = api.bodies
    assert first["model"] == MODEL and first["output_config"] == {"effort": "low"}
    assert (first["system"], first["tools"]) == (second["system"], second["tools"])
    assert second["messages"][: len(first["messages"])] == first["messages"]
    replayed = second["messages"][len(first["messages"])]
    assert replayed["role"] == "assistant"
    assert replayed["content"][0] == {"type": "thinking", "thinking": "", "signature": "sig"}


@pytest.mark.parametrize("stop", ["max_tokens", "refusal"])
def test_ask_runs_no_tool_from_a_turn_that_did_not_finish(api: Api, stop: str) -> None:
    api.blocks([TOOL], stop)
    with pytest.raises(RuntimeError, match="did not finish"):
        ask(api)
    assert len(api.bodies) == 1


def test_asyncio_client_is_the_real_one(api: Api) -> None:
    api.text("Hello.")
    turn = asyncio.run(ToolModel(settings()).turn([{"role": "user", "content": "hi"}]))
    assert turn["stop_reason"] == "end_turn"
