import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from agent.evidence import Window
from agent.runner import Job


@pytest.mark.parametrize(
    ("author", "answer", "seen", "accepted"),
    [
        ("opus", "APPROVE", [1, 0], True),
        ("astra", "REJECT", [0, 1], False),
        ("opus", "APPROVE", [0, 0], False),
        ("astra", "APPROVE extra text", [0, 1], False),
    ],
)
async def test_review_is_relative_and_logs_the_decision(
    author, answer, seen, accepted, capsys, monkeypatch
):
    monkeypatch.delenv("AGENT_EVIDENCE_DIR", raising=False)
    room = MagicMock(api=AsyncMock(return_value={"revisions": []}))
    job = Job(room, {}, {"lease": {"id": "job"}}, Window([], [MagicMock(ref="held")]))
    before = {"psnr": 12, "lpips": 0.4, "depthMm": 500}
    score = dict(before, lpips=0.3)
    job.compute = AsyncMock(
        return_value={
            "before": before,
            "score": score,
            "samples": [{"ref": "held", "before": before, "repeat": before, "score": score}],
            "worst": ["YQ==", "Yg=="],
        }
    )
    reviewer = "astra" if author == "opus" else "opus"

    async def ask(role, prompt, tools):
        assert role == reviewer
        (compare,) = await tools.list_tools()
        assert compare.name == "compare"
        assert "held photo | current version | candidate" in prompt
        assert "closer to the held photo than the current version" in prompt
        assert "no invented detail" in prompt
        assert "every" in prompt and "0 to 1" in prompt
        assert "Reject visible artifacts" not in prompt
        for i in seen:
            await tools.call_tool("compare", {"index": i})
        return answer

    job.models.ask = ask
    studio = MagicMock(proposed=[{"key": "chair"}], frames={}, source="")
    assert await job.review(author, studio, 1, []) is accepted
    assert any(c.args[0] == "/agent/versions" for c in room.api.await_args_list) is accepted
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [e["event"] for e in events] == ["judged", "review"]
    event = events[-1]
    assert event["author"] == author and event["reviewer"] == reviewer
    assert event["verdict"] == ("APPROVE" if answer == "APPROVE" else "REJECT")
    assert event["inspected"] == len(set(seen)) and event["required"] == 2
    assert event["valid"] == (answer in {"APPROVE", "REJECT"})
    assert event["accepted"] is accepted
    assert "extra text" not in json.dumps(event)
