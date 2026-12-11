"""The rules that spend or save money: frame planner, resume and budget gate."""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import settings
from plan import (
    BudgetError,
    Chapter,
    billed_by_app,
    forecast_usd,
    gate,
    hourly_usd,
    load_chapters,
    parse_pairs,
    pending,
    plan_frames,
    spend_to_date,
    task_timeout_s,
)

TIMELINE = {
    "fps": 24,
    "chapters": [
        {"name": "opening", "start": 0, "frames": 1, "hold": True},
        {"name": "descent", "start": 1, "frames": 3},
        {"name": "map", "start": 4, "frames": 48, "hold": True},
        {"name": "end", "start": 52, "end": 54},
        {"name": "again", "start": 54, "frames": 1, "hold": True, "source": 3},
    ],
}


def test_chapters_read_from_list_or_mapping():
    as_list = load_chapters(TIMELINE)
    as_map = load_chapters({"chapters": {"descent": {"start": 1, "length": 3}}})
    assert as_list[3] == Chapter("end", 52, 2, False)
    assert as_list[4] == Chapter("again", 54, 1, True, source=3)
    assert as_map == [Chapter("descent", 1, 3, False)]


def test_chapter_without_length_is_an_error():
    with pytest.raises(ValueError, match="no length"):
        load_chapters({"chapters": [{"name": "x", "start": 0}]})


def test_plan_renders_holds_once_skips_sourced_holds_and_numbers_frames_globally():
    jobs = plan_frames(load_chapters(TIMELINE), crops=("wide",))
    assert [j.key for j in jobs] == [
        "wide/opening/0000.png",
        "wide/descent/0000.png",
        "wide/descent/0001.png",
        "wide/descent/0002.png",
        "wide/map/0000.png",
        "wide/end/0000.png",
        "wide/end/0001.png",
    ]
    assert [j.frame for j in jobs] == [0, 1, 2, 3, 4, 52, 53]


def test_plan_covers_both_crops_and_filters_chapters():
    chapters = load_chapters(TIMELINE)
    assert len(plan_frames(chapters)) == 14
    only = plan_frames(chapters, only={"descent"})
    assert {j.crop for j in only} == {"wide", "tall"} and len(only) == 6
    with pytest.raises(ValueError, match="unknown chapters"):
        plan_frames(chapters, only={"chase"})
    with pytest.raises(ValueError, match="unknown crop"):
        plan_frames(chapters, crops=("square",))


def test_resume_skips_finished_frames_only():
    jobs = plan_frames(load_chapters(TIMELINE), crops=("tall",))
    done = {"tall/descent/0000.png", "tall/descent/0002.png", "wide/descent/0001.png"}
    left = pending(jobs, done)
    assert [j.key for j in left] == [
        "tall/opening/0000.png",
        "tall/descent/0001.png",
        "tall/map/0000.png",
        "tall/end/0000.png",
        "tall/end/0001.png",
    ]
    assert pending(jobs, {j.key for j in jobs}) == []


def test_still_pairs():
    assert parse_pairs(["wide:120", "tall:7"]) == [("wide", 120), ("tall", 7)]
    for bad in ["wide", "square:1", "wide:x"]:
        with pytest.raises(ValueError):
            parse_pairs([bad])


def test_still_pairs_per_scene():
    """A still's crops parse for its own scene only; the film's crops stay the film's."""
    urban = settings.SCENES["urban"]["crops"]
    assert parse_pairs(["urban_wide:1", "urban_tall:1"], urban) == [
        ("urban_wide", 1),
        ("urban_tall", 1),
    ]
    with pytest.raises(ValueError):
        parse_pairs(["wide:1"], urban)
    with pytest.raises(ValueError):
        parse_pairs(["urban_wide:1"])  # not a film crop


def test_still_crops_stay_out_of_the_film():
    # CROPS also holds the hillside look-dev crops (drone, hero); the film renders FILM_CROPS only.
    assert settings.FILM_CROPS == ("wide", "tall")
    assert not set(settings.STILL_CROPS) & set(settings.CROPS)
    assert settings.crop_spec("urban_tall") == {
        "camera": "cam_urban_tall",
        "resolution": (1080, 1920),
    }
    assert settings.crop_spec("wide")["camera"] == "cam_wide"
    with pytest.raises(KeyError):
        settings.crop_spec("square")
    with pytest.raises(ValueError):
        plan_frames([Chapter("a", 0, 1, False)], crops=("urban_wide",))


RATES = {
    "gpu_hour_cost_l4": "0.74",
    "cpu_hour_cost": "0.0473",
    "mem_gib_hour_cost": "0.008",
}


def test_price_and_forecast():
    rate = hourly_usd(RATES, "L4", cpu=4, mem_gib=16)
    assert rate == pytest.approx(0.74 + 4 * 0.0473 + 16 * 0.008)
    assert forecast_usd(3600, 10.0, rate) == pytest.approx(10 * rate)
    with pytest.raises(ValueError):
        hourly_usd(RATES, "T4", 4, 16)


def test_timeout_is_at_least_twice_the_forecast():
    assert task_timeout_s(None) == 1800
    assert task_timeout_s(100.0) == 600
    assert task_timeout_s(400.2) == 801


def test_gate_refuses_over_cap_unless_allowed():
    gate(forecast=1.0, spent=3.99, cap=5.0)
    with pytest.raises(BudgetError, match="over the \\$5.00 cap"):
        gate(forecast=1.0, spent=4.01, cap=5.0)
    gate(forecast=30.0, spent=4.0, cap=5.0, allow_over=True)
    with pytest.raises(ValueError):
        gate(forecast=-1.0, spent=0.0, cap=5.0)


BILLING = [
    {"object_id": "ap-a", "description": "hex-film-render", "cost": "0.10"},
    {"object_id": "ap-a", "description": "hex-film-render", "cost": "0.05"},
    {"object_id": "ap-b", "description": "hex-film-render", "cost": "0.40"},
    {"object_id": "ap-x", "description": "wireless-charging-vv-t2", "cost": "9.00"},
]


def test_billing_counts_only_film_apps():
    assert billed_by_app(BILLING) == pytest.approx({"ap-a": 0.15, "ap-b": 0.40})


def test_spend_adds_forecasts_billing_has_not_caught_up_with():
    billed = billed_by_app(BILLING)
    covered = datetime(2026, 12, 10, 21, 0)
    ledger = [
        # Fully billed: billing wins, even though the forecast was higher.
        {"app_id": "ap-a", "forecast_usd": 0.50, "ended": "2026-12-10T20:30:00"},
        # Ended after billing's last whole hour: count the larger of billed and forecast.
        {"app_id": "ap-b", "forecast_usd": 1.00, "ended": "2026-12-10T21:10:00"},
        # Still running (no end yet) and not billed at all.
        {"app_id": "ap-c", "forecast_usd": 0.30, "ended": None},
    ]
    assert spend_to_date(billed, ledger, covered) == pytest.approx(0.15 + 1.00 + 0.30)
    assert spend_to_date(billed, [], covered) == pytest.approx(0.55)
