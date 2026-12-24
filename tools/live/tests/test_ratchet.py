import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from agent.evidence import Window
from agent.model_ratchet import assess
from agent.runner import Job


def test_isolated_services_ship_the_same_ratchet():
    root = Path(__file__).resolve().parents[3]
    api = root / "apps/api/app/services/model_ratchet.py"
    runner = root / "tools/live/agent/model_ratchet.py"
    assert runner.read_bytes() == api.read_bytes()


@pytest.mark.parametrize(
    "gain, verdict",
    [(-3, "regression"), (-2, "within"), (0, "within"), (3, "within"), (4, "within"), (5, "gain")],
)
def test_asymmetric_bands_use_paired_differences(gain, verdict):
    # Across very different cameras the paired gains are gain ± 2, so SE = 2.
    rows = []
    for ref, psnr, deviation in (("a", 10, -2), ("b", 30, 2)):
        before = {"psnr": psnr, "lpips": 0.4, "depthMm": 200}
        score = dict(before, psnr=psnr + gain + deviation)
        rows.append({"ref": ref, "before": before, "repeat": before, "score": score})
    result = assess(rows, ["a", "b"])
    assert result.comparison["psnr"] == {
        "repeatSpread": 0,
        "pairedSe": 2,
        "noise": 2,
        "gainThreshold": 4,
        "verdict": verdict,
    }
    assert result.improved == (verdict == "gain")
    for row in rows:
        row["score"]["depthMm"] -= 1
    assert assess(rows, ["a", "b"]).improved == (verdict != "regression")


@pytest.mark.parametrize("parent", [0, 1])
async def test_office_comparison_reaches_review_and_sends_only_measurements(
    parent, tmp_path, monkeypatch
):
    monkeypatch.setenv("AGENT_EVIDENCE_DIR", str(tmp_path))
    # Reproduce the Office means with synthetic paired camera differences.
    before = {"psnr": 15.45, "lpips": 0.46623, "depthMm": 266}
    score = {"psnr": 15.52, "lpips": 0.46646, "depthMm": 251}
    held = [MagicMock(ref=str(i)) for i in range(4)]
    samples = [
        {
            "ref": f.ref,
            "before": before,
            "repeat": before,
            "score": dict(score, lpips=score["lpips"] + d),
        }
        for f, d in zip(held, [-0.001, 0.001] * 2, strict=True)
    ]
    room = MagicMock(api=AsyncMock(return_value={"revisions": []}))
    job = Job(room, {}, {"lease": {"id": "job"}}, Window([], held))
    job.baseline = [{"key": "frozen"}]
    frozen = job.baseline
    old = [{"key": "v1"}]
    job.compute = AsyncMock(
        return_value={"before": before, "score": score, "samples": samples, "worst": ["YQ=="]}
    )

    async def review(role, prompt, tools):
        assert role == "astra"
        await tools.call_tool("compare", {"index": 0})
        return "APPROVE"

    job.models.ask = review
    studio = MagicMock(proposed=[{"key": "proposal"}], frames={"train": None}, source="")
    assert await job.review("opus", studio, parent, old)
    assert job.compute.await_args.args[1]["old"] is (old if parent else frozen)
    path, draft = room.api.await_args.args
    assert path == "/agent/versions"
    assert draft["samples"] == samples and "comparison" not in draft and "noise" not in draft
    (report,) = tmp_path.glob("*/scores.json")
    saved = json.loads(report.read_text())
    assert saved["comparison"]["lpips"]["verdict"] == "within"
    assert saved["comparison"]["depthMm"]["verdict"] == "gain"
    assert saved["samples"] == samples
