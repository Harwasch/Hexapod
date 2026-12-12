"""Each still scene renders only its own crops, and the film's crops are untouched by them."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import settings


def test_each_still_scene_owns_its_crops():
    assert settings.SCENES["urban"]["crops"] == ("urban_wide", "urban_tall")
    assert settings.SCENES["basecamp"]["crops"] == ("basecamp_wide", "basecamp_tall")
    assert settings.SCENES["basecamp"]["blend"] == "basecamp.blend"
    for name in ("urban", "basecamp"):
        for crop in settings.SCENES[name]["crops"]:
            assert crop in settings.STILL_CROPS and crop not in settings.CROPS


def test_basecamp_crops_are_the_films_frame_sizes():
    assert settings.crop_spec("basecamp_wide")["resolution"] == (1920, 1080)
    assert settings.crop_spec("basecamp_tall")["resolution"] == (1080, 1920)
    assert settings.crop_spec("basecamp_tall")["camera"] == "cam_basecamp_tall"
