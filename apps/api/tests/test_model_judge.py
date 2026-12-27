"""The Modal judge behind propose_model, against a stand-in for the Modal client."""

import sys
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from app.config import Settings
from app.services.model_judge import (
    FrameRef,
    JudgeRequest,
    JudgeUnavailableError,
    ModalJudge,
    UnavailableJudge,
    get_judge,
)

REQUEST = JudgeRequest(
    scene_id=uuid4(),
    train=[],
    held=[FrameRef(id="h", version=7, pose=[0, 0, 0, 0, 0, 0, 1], pixels=b"T2KF")],
    old=[{"key": "a"}],
    new=[{"key": "b"}],
)
METRICS = {"psnr": 1.0, "lpips": 0.1, "depthMm": 1.0}
#: What tools/live/agent/place_judge.py answers (its own tests pin the same keys).
ANSWER = {
    "before": METRICS,
    "score": METRICS,
    "samples": [{"ref": "h", "before": METRICS, "repeat": METRICS, "score": METRICS}],
    "renders": [{"ref": "h", "photo": b"\xff\xd8\xff", "render": b"\xff\xd8\xff"}],
    "overlays": [b"png"],
    "regions": [
        {"bounds": [0, 0, 0, 1, 1, 1], "psnr": 9.0, "lpips": 0.6, "depth_mm": 3.0, "overlay": 0}
    ],
}


class FakeModal:
    def __init__(self, answer: Any) -> None:
        self.answer = answer
        self.sent: list[Any] = []
        self.cancelled = False

    def from_name(self, app: str, function: str) -> Any:
        assert (app, function) == ("hex-agent", "judge_place")
        return SimpleNamespace(spawn=self.spawn)

    def spawn(self, data: Any) -> Any:
        self.sent.append(data)
        return SimpleNamespace(get=self.get, cancel=self.cancel)

    def get(self, timeout: float) -> Any:
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def cancel(self, terminate_containers: bool) -> None:
        self.cancelled = terminate_containers


def modal(monkeypatch: pytest.MonkeyPatch, answer: Any) -> FakeModal:
    fake = FakeModal(answer)
    monkeypatch.setitem(sys.modules, "modal", SimpleNamespace(Function=fake))
    return fake


def test_the_judge_is_off_until_its_app_is_named() -> None:
    assert isinstance(get_judge(Settings(_env_file=None, agent_judge_app="")), UnavailableJudge)
    judge = get_judge(Settings(_env_file=None, agent_judge_app="hex-agent"))
    assert isinstance(judge, ModalJudge) and judge.app == "hex-agent" and judge.cents == 10


def test_frames_and_models_go_out_and_measurements_come_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = modal(monkeypatch, ANSWER)
    result = ModalJudge("hex-agent", 10).evaluate(REQUEST)
    held = [{"id": "h", "pose": [0, 0, 0, 0, 0, 0, 1], "pixels": b"T2KF"}]
    assert fake.sent == [{"train": [], "held": held, "old": [{"key": "a"}], "new": [{"key": "b"}]}]
    assert result.samples == ANSWER["samples"] and result.regions[0].depth_mm == 3


@pytest.mark.parametrize("answer", [RuntimeError("frame h"), TimeoutError(), {"before": 1}])
def test_a_failure_is_plain_and_names_no_held_frame(
    monkeypatch: pytest.MonkeyPatch, answer: Any
) -> None:
    fake = modal(monkeypatch, answer)
    with pytest.raises(JudgeUnavailableError, match="did not answer") as caught:
        ModalJudge("hex-agent", 10).evaluate(REQUEST)
    assert "frame h" not in str(caught.value)
    assert fake.cancelled is isinstance(answer, TimeoutError)
