"""`stills --scene`: the task points at the scene's own .blend, and bad crops fail before any upload."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cli


def test_blend_task_names_the_scene_blend():
    assert (
        cli.blend_task("wide", 3, "stills/x.png")["blend"]
        == "cache/blend/hillside.blend"
    )
    t = cli.blend_task(
        "urban_wide", 1, "stills/urban_wide_0001.png", scene="urban", force=True
    )
    assert t["blend"] == "cache/blend/urban.blend"
    assert t["crop"] == "urban_wide" and t["force"] is True
    assert cli.blend_path("urban") == cli.CACHE / "blend/urban.blend"


def test_stills_rejects_another_scenes_crop_before_uploading(monkeypatch):
    def no_upload(**_):
        raise AssertionError("uploaded before the crops were checked")

    monkeypatch.setattr(cli, "upload", no_upload)
    with pytest.raises(ValueError):
        cli.main(["stills", "--scene", "urban", "wide:1"])
    with pytest.raises(ValueError):
        cli.main(["stills", "urban_wide:1"])  # the hillside has no urban camera
