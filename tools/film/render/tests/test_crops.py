"""The drone look-dev crops ride alongside the film's two without changing them."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import settings
from plan import parse_pairs, plan_frames

TIMELINE = {
    "fps": 24,
    "chapters": [
        {"name": "chase", "start": 0, "frames": 4, "hold": False},
        {"name": "map", "start": 4, "frames": 1, "hold": True},
    ],
}


def test_film_crops_unchanged():
    assert settings.FILM_CROPS == ("wide", "tall")
    assert settings.CROPS["wide"] == {"camera": "cam_wide", "resolution": (1920, 1080)}
    assert settings.CROPS["tall"] == {"camera": "cam_tall", "resolution": (1080, 1920)}


def test_drone_crops_render_as_stills():
    assert settings.CROPS["drone_wide"]["camera"] == "cam_drone_wide"
    assert settings.CROPS["drone_tall"]["resolution"] == (1080, 1920)
    assert parse_pairs(["drone_wide:162", "drone_tall:162"]) == [
        ("drone_wide", 162),
        ("drone_tall", 162),
    ]


def test_the_film_plan_still_renders_only_the_film_crops():
    from plan import load_chapters

    jobs = plan_frames(load_chapters(TIMELINE))
    assert {j.crop for j in jobs} == {"wide", "tall"}
