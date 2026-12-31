import runpy
from pathlib import Path

import modal
import pytest


def test_isolated_snapshot_deployment(monkeypatch: pytest.MonkeyPatch) -> None:
    name = "worldops-live-vision-test-local"
    monkeypatch.setenv("LIVE_VISION_APP", name)
    options = {}
    original = modal.App.cls

    def capture(app, **kwargs):
        options.update(kwargs)
        return original(app, **kwargs)

    monkeypatch.setattr(modal.App, "cls", capture)
    module = runpy.run_path(str(Path(__file__).resolve().parents[3] / "infra/modal/live_vision.py"))
    assert module["app"].name == name
    assert options["max_containers"] == 1 and options["gpu"] == "L4"
    assert options["enable_memory_snapshot"]
    assert options["experimental_options"] == {"enable_gpu_snapshot": True}
