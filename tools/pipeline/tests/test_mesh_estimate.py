"""Make it better prices: providers table x stated stage seconds, as ranges."""

from __future__ import annotations

import pytest

import mesh_estimate
from recipe import load_recipe


def test_estimate_reads_the_recipes_own_defaults() -> None:
    recipe = load_recipe("photo-mesh")
    stages = {stage.id: stage.params for stage in recipe.stages}
    for stage, values in mesh_estimate.RECIPE_DEFAULTS.items():
        for key, value in values.items():
            assert stages[stage][key] == value


@pytest.mark.parametrize("option", [o.id for o in mesh_estimate.OPTIONS])
def test_every_option_is_a_valid_override_of_the_recipe(option: str) -> None:
    focus = {"center": [0.0, 0.0, -1.0], "radiusM": 0.5}
    chosen = mesh_estimate.BY_ID[option]
    overrides = mesh_estimate.params(option, focus if chosen.needs_focus else None)
    merged = load_recipe("photo-mesh").with_params(overrides)
    mesh = next(stage for stage in merged.stages if stage.id == "mesh")
    if chosen.needs_focus:
        assert mesh.params["focus"] == focus
        with pytest.raises(ValueError, match="needs"):
            mesh_estimate.params(option)
    else:
        with pytest.raises(ValueError, match="takes no"):
            mesh_estimate.params(option, focus)


def test_automatic_build_of_a_four_minute_scan_costs_cents_not_dollars() -> None:
    auto = mesh_estimate.estimate("auto", 240)
    # 360-720 kept frames before the 350 cap.
    assert auto.frames == (350, 350)
    low, high = auto.usd
    assert 0.3 < low < high < 2.0
    # The timed 350-photo scan: 41 min on the L4 and 13 for its cameras.
    assert 45 < auto.minutes < 90


def test_options_cost_more_than_the_automatic_build_and_rank_sensibly() -> None:
    auto = mesh_estimate.estimate("auto", 240)
    detail = mesh_estimate.estimate("detail", 240)
    texture = mesh_estimate.estimate("texture", 240)
    for option in (detail, texture):
        assert option.usd[0] > auto.usd[0] and option.usd[1] > auto.usd[1]
    assert detail.usd[1] > texture.usd[1]
    # A short scan keeps fewer frames than the cap and costs less.
    short = mesh_estimate.estimate("auto", 30)
    assert short.frames == (45, 90) and short.usd[1] < auto.usd[1]


def test_cache_pricing_uses_selected_views_and_skips_pose_and_coarse() -> None:
    texture = mesh_estimate.estimate("texture", 240, cached_frames=350)
    assert texture.frames == (350, 350) and texture.minutes == 18
    assert texture.usd == (0.15, 0.6)
    detail = mesh_estimate.estimate("detail", 240, cached_frames=350)
    area = mesh_estimate.estimate("area", 240, cached_frames=350)
    assert area.frames == (10, 120)
    assert texture.minutes < area.minutes < detail.minutes
    for option in mesh_estimate.BY_ID:
        assert (
            mesh_estimate.estimate(option, 240, cached_frames=350).usd[1]
            < mesh_estimate.estimate(option, 240).usd[1]
        )
