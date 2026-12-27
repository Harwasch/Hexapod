"""All shipped recipes, end to end, on a machine with no GPU and no network."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import seeded_workdir
from executor import execute
from plan import plan_recipe
from recipe import load_recipe, recipe_dir
from runners import RunnerSet

SPLAT_RECIPES = ["splat-ingest", "photo-reconstruct"]
RECIPES = [
    *SPLAT_RECIPES,
    "model-reconstruct",
    "photo-fullres",
    "photo-mesh",
    "browser-mesh",
    "live-mesh",
]


@pytest.mark.parametrize("name", RECIPES)
def test_recipe_runs_end_to_end_under_the_stub_runner(name: str, tmp_path: Path) -> None:
    recipe = load_recipe(name)
    workdir = seeded_workdir(tmp_path / "run")

    result = execute(recipe, workdir, RunnerSet.stubbed())

    assert [step.stage_id for step in result.steps] == [s.id for s in recipe.stages]
    assert all(step.runner == "stub" for step in result.steps)
    # Every stage's declared produces exist, are non-empty, and are in the manifest.
    for artifact in result.artifacts:
        path = workdir.root / artifact.path
        assert path.exists()
        assert artifact.bytes > 0
        assert artifact.checksum.startswith("sha256:")
    assert json.loads(workdir.manifest_path.read_text())["artifacts"]
    assert json.loads(workdir.recipe_path.read_text())["recipe"]["name"] == name


@pytest.mark.parametrize("name", SPLAT_RECIPES)
def test_every_splat_recipe_ends_in_a_registration(name: str, tmp_path: Path) -> None:
    workdir = seeded_workdir(tmp_path / "run")

    result = execute(load_recipe(name), workdir, RunnerSet.stubbed())

    # Both lanes converge: same canonical splat, same tileset, same registration.
    assert {"canonical.ply", "splat", "georef.json", "registration.json"} <= set(result.by_name)
    tiles = workdir.root / result.artifact("splat").path
    assert sorted(entry.name for entry in tiles.iterdir()) == [
        "collision.bin",
        "splat.glb",
        "tileset.json",
        "viewcones.bin",
    ]


def test_photo_reconstruct_sends_pose_align_train_and_quality_off_the_worker() -> None:
    """`train` to a GPU; `pose`, `align` and `quality` to Modal's CPU box, because
    COLMAP's extraction (twice: an epoch's own frames, then them against its reference's)
    and projecting every gaussian into every frame all want more memory than the 2 GB
    worker has to spare. Nothing else leaves the worker (recipe 11 removed the parent
    optimiser, which never ran)."""
    recipe = load_recipe("photo-reconstruct")
    plan = plan_recipe(recipe)

    assert recipe.version == 18
    assert plan.gpu_stages == ("pose", "align", "train", "quality")
    tiers = {stage.id: stage.gpu.tier for stage in plan.stages if stage.gpu is not None}
    assert tiers == {"pose": "cpu4", "align": "cpu4", "train": "l4", "quality": "cpu4"}
    # Registered before training (a gate there fails before any L4 time), and `place`
    # reads the alignment; the site's context is a recipe input the worker seeds.
    order = [stage.id for stage in plan.stages]
    assert order.index("georeference") < order.index("align") < order.index("train")
    assert plan.origins["epoch_alignment.json"] == "align"
    assert plan.origins["site_context"] == "<input>"
    place = next(stage for stage in plan.stages if stage.id == "place")
    assert place.inputs["epoch_alignment.json"] == "stages/align/out/epoch_alignment.json"
    register = next(stage for stage in plan.stages if stage.id == "register")
    assert register.inputs["epoch_alignment.json"] == "stages/align/out/epoch_alignment.json"
    # `place` records the similarity it applied; `package` merges its own parents.
    assert plan.origins["placement.json"] == "place"
    assert "lod_parents" not in plan.origins
    package = next(stage for stage in plan.stages if stage.id == "package")
    assert "lod_parents" not in package.inputs
    # The confidence grid: binned from quality's evidence after place, shipped by package.
    assert plan.origins["support"] == "quality"
    assert plan.origins["confidence"] == "confidence"
    assert package.inputs["confidence"] == "stages/confidence/out/confidence"
    grid = next(stage for stage in plan.stages if stage.id == "confidence")
    assert grid.gpu is None
    assert grid.inputs == {
        "support": "stages/quality/out/support",
        "placement.json": "stages/place/out/placement.json",
        "epoch_alignment.json": "stages/align/out/epoch_alignment.json",
        "site_context": "inputs/site_context",
        "georef.json": "stages/georeference/out/georef.json",
    }
    assert order.index("place") < order.index("confidence") < order.index("package")
    assert grid.params == {
        "base_cell_m": 0.25,
        "min_cell_gaussians": 16,
        "max_cells": 1 << 22,
        "pyramid_levels": 8,
    }
    # The height surfaces: on the confidence grid's plane, after it, shipped by package.
    heights = next(stage for stage in plan.stages if stage.id == "surface")
    assert heights.impl.name == "height_surface" and heights.gpu is None
    assert heights.inputs == {
        "canonical.ply": "stages/place/out/canonical.ply",
        "poses": "stages/pose/out/poses",
        "placement.json": "stages/place/out/placement.json",
        "confidence": "stages/confidence/out/confidence",
        "georef.json": "stages/georeference/out/georef.json",
    }
    assert package.inputs["surface"] == "stages/surface/out/surface"
    assert order.index("confidence") < order.index("surface") < order.index("package")
    assert heights.params == {
        "ground_window_m": 5.0,
        "min_samples": 3,
        "sigma_floor_m": 0.01,
        "min_splat_alpha": 0.5,
    }
    # The trainer's splat is in COLMAP's frame; `quality` gates it and `place` is what
    # makes the gated one canonical.
    assert plan.origins["trained.ply"] == "train"
    assert plan.origins["gated.ply"] == "quality"
    assert plan.origins["canonical.ply"] == "place"
    assert plan.origins["coverage_enu.ply"] == "place"
    place = next(stage for stage in plan.stages if stage.id == "place")
    assert place.inputs["gated.ply"] == "stages/quality/out/gated.ply"
    assert place.inputs["coverage.ply"] == "stages/quality/out/coverage.ply"
    assert plan.origins["upload"] == "<input>"


def test_splat_ingest_needs_no_gpu_at_all() -> None:
    assert plan_recipe(load_recipe("splat-ingest")).gpu_stages == ()


def test_splat_ingest_measures_no_confidence() -> None:
    """A splat upload carries no capture evidence: no support, no grid -- "not measured"."""
    plan = plan_recipe(load_recipe("splat-ingest"))
    assert "confidence" not in plan.origins and "support" not in plan.origins
    assert "surface" not in plan.origins


def test_a_gpu_stage_with_no_gpu_runner_is_refused_before_anything_runs(tmp_path: Path) -> None:
    from errors import NoRunnerError

    workdir = seeded_workdir(tmp_path / "run")
    with pytest.raises(NoRunnerError, match=r"stage 'pose'.*remotely on tier 'cpu4'"):
        execute(load_recipe("photo-reconstruct"), workdir, RunnerSet.local())
    assert not workdir.stages_dir.exists()


def test_every_shipped_recipe_is_valid() -> None:
    found = sorted(p.stem for p in recipe_dir().glob("*.yaml"))
    assert found == sorted(RECIPES)
    for name in found:
        plan_recipe(load_recipe(name))


def test_parameter_overrides_merge_over_a_recipes_own() -> None:
    """How a run carries what the recipe file cannot know: where this capture is."""
    recipe = load_recipe("splat-ingest")

    placed = recipe.with_params({"georeference": {"lat": 51.5, "lon": -0.12}})

    before = {stage.id: dict(stage.params) for stage in recipe.stages}
    after = {stage.id: dict(stage.params) for stage in placed.stages}
    assert after["georeference"]["lat"] == 51.5
    # Merged, not replaced: the recipe's own uncertainty survives an override of the
    # coordinate, and every other stage is untouched.
    assert after["georeference"]["uncertainty_m"] == before["georeference"]["uncertainty_m"]
    assert after["package"] == before["package"]
    assert before["georeference"]["lat"] == 0.0, "the original recipe is not mutated"


def test_an_override_for_a_stage_the_recipe_does_not_have_is_refused() -> None:
    from errors import RecipeError

    with pytest.raises(RecipeError, match="does not have"):
        load_recipe("splat-ingest").with_params({"trian": {"iterations": 1}})


def test_photo_reconstruct_describes_every_frame_and_seeds_pose_from_it() -> None:
    plan = plan_recipe(load_recipe("photo-reconstruct"))
    by_id = {stage.id: stage for stage in plan.stages}

    assert plan.recipe.version == 18
    assert plan.origins["frames_meta.json"] == "normalize"
    assert by_id["pose"].inputs["frames_meta.json"] == "stages/normalize/out/frames_meta.json"
    assert by_id["pose"].params["focal_from"] == "exif"
    assert by_id["pose"].params.get("hold_focal") is None
    normalize = by_id["normalize"].params
    assert normalize["hdr"] == "auto"
    # The exposure gate ships off: no measurement backs a threshold.
    assert normalize.get("max_clipped_frames_fraction") is None


def test_photo_reconstruct_registers_each_epoch_with_every_gate_off() -> None:
    """M3b (D4): GNSS priors in pose, the seeded RANSAC in georeference, and align with
    the extraction settings pose used -- and not one gate on, since no recorded
    measurement backs a threshold."""
    plan = plan_recipe(load_recipe("photo-reconstruct"))
    by_id = {stage.id: stage for stage in plan.stages}

    assert by_id["pose"].params["pose_priors"] == "auto"
    assert by_id["georeference"].params["aligner"] == "ransac"
    align = by_id["align"].params
    for key in ("max_features", "max_image_size", "first_octave"):
        assert align[key] == by_id["pose"].params[key], key
    assert (align["max_frames"], align["seed"], align["min_registered_fraction"]) == (60, 0, 0.5)
    for gate in (
        "fail_unaligned",
        "max_check_target_rmse_m",
        "fail_check_targets_out_of_tolerance",
        "max_alignment_rms_m",
        "max_gnss_visual_offset_m",
    ):
        assert align.get(gate) is None, gate
    for gate in ("fail_below_registered_fraction", "max_mean_reprojection_error_px"):
        assert by_id["pose"].params.get(gate) is None, gate
