import base64
import json
from unittest.mock import AsyncMock, MagicMock

from agent.evidence import Window
from agent.runner import Job
from agent.workspace import Workspace


async def test_no_proposal_survives_a_fresh_claim_without_publishing(tmp_path, monkeypatch):
    monkeypatch.setattr(Workspace, "execute", AsyncMock(return_value="exit 0\n"))
    steps = []
    source = json.dumps({"notes.md": base64.b64encode(b"Prior work").decode()})

    async def api(path, body=None):
        if path == "/library":
            return {"classes": [], "instances": []}
        if path == "/agent/versions/1":
            return {"source": source, "objects": []}
        assert path == "/agent/steps"
        steps.append(body)

    async def run(index):
        root = tmp_path / str(index)
        root.mkdir()
        status = {
            "lease": {"id": str(index), "region": "0,0"},
            "versions": [{"version": 1}],
            "steps": list(steps),
            "tasks": [],
        }
        job = Job(
            MagicMock(api=api),
            {"scene": {"id": "place"}, "elements": [], "events": []},
            status,
            Window([], []),
        )

        async def ask(author, prompt, tools):
            assert author == "opus"
            notes = (root / "notes.md").read_text()
            assert notes.startswith("Prior work")
            if index:
                assert notes.splitlines()[-1] == steps[1]["reason"]
            job.models.turns -= 22
            job.models.opus_budget -= 1.2345
            await tools.call_tool("act", {"action": "schedule", "seconds": 120})
            return "Missing\n   table view.\x00 " + "x" * 250 + "omitted"

        job.models.ask = ask
        await job.build(Workspace(root))
        assert steps[-1]["action"] == "rejected"
        assert steps[-1]["scheduleSeconds"] == 120
        reason = steps[-1]["reason"]
        assert "22 turns" in reason and "$1.2345" in reason
        assert "Missing table view." in reason and "omitted" not in reason
        assert len(reason) <= 160 and reason.isprintable()

    await run(0)
    await run(1)


def test_notes_exclude_unrelated_rejections_and_already_restored_history():
    from agent.runner import closing_note, previous_note

    note = closing_note("  ", 3, 0.6)
    assert "No closing answer" in note
    prior = {"action": "rejected", "reason": note}
    assert previous_note([prior, {"action": "blocked", "reason": "quota"}]) == note
    assert previous_note([prior, {"action": "done"}]) is None
    assert previous_note([prior, {"action": "rejected", "reason": None}]) is None
