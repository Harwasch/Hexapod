import base64
import json
from pathlib import Path

import pytest

from agent.runner import keep_evidence


def test_keep_evidence_is_off_without_the_operator_setting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("AGENT_EVIDENCE_DIR", raising=False)
    keep_evidence("opus", {"before": {}, "score": {}, "worst": []})
    assert not list(tmp_path.iterdir())


def test_keep_evidence_writes_scores_and_both_comparisons(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_EVIDENCE_DIR", str(tmp_path))
    jpg = base64.b64encode(b"\xff\xd8jpeg").decode()
    keep_evidence(
        "opus",
        {"before": {"psnr": 1.0}, "score": {"psnr": 2.0}, "worst": [jpg], "baselineWorst": [jpg]},
    )
    (out,) = tmp_path.iterdir()
    assert json.loads((out / "scores.json").read_text())["score"] == {"psnr": 2.0}
    assert (out / "worst-0.jpg").read_bytes() == b"\xff\xd8jpeg"
    assert (out / "baselineWorst-0.jpg").exists()
