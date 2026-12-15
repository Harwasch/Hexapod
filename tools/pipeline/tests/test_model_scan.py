import json
from pathlib import Path
from typing import Any, cast

import pytest

import capture_bundle
import model_scan
from contracts import StageContext
from plan import plan_recipe
from recipe import load_recipe


def test_split_is_disjoint_and_keeps_exact_camera(tmp_path: Path) -> None:
    frames = tmp_path / "frames"
    held = tmp_path / "held"
    held.mkdir()
    frames.mkdir()
    rows: list[dict[str, Any]] = []
    for i in range(20):
        file = f"still_{i:08d}.jpg"
        (tmp_path / file).write_text(str(i))
        rows.append({"frame": {"timestamp": i + 0.3, "index": i, "intrinsics": [i]}, "file": file})
    bundle = capture_bundle.Bundle(tmp_path, {}, [], [], None, tuple(rows))
    meta = model_scan.partition(bundle, frames, held)
    assert meta["arkit"][0]["timestamp"] == 0
    assert [f["index"] for f in meta["arkit"]] == list(range(18))
    assert {int(p.read_text()) for p in frames.iterdir()} == set(range(20)) - {5, 15}
    assert json.loads((held / "cameras.json").read_text()) == [
        {**rows[i]["frame"], "file": rows[i]["file"]} for i in [5, 15]
    ]
    plan = plan_recipe(load_recipe("model-reconstruct"))
    assert [s.id for s in plan.stages] == ["normalize", "pose", "mesh"]
    assert "holdout" not in dict(plan.stages[1].inputs)
    assert "holdout" in dict(plan.stages[2].inputs)
    with pytest.raises(ValueError, match="eleven"):
        model_scan.partition(capture_bundle.Bundle(tmp_path, {}, [], [], None), frames, held)


def test_fallback_undistorts_before_dense_mesh(tmp_path: Path) -> None:
    commands: list[list[str]] = []

    class Stub:
        work_dir = tmp_path

        def input(self, name: str) -> Path:
            return tmp_path / name

        def run(self, argv: list[str]) -> None:
            commands.append(argv)

    assert model_scan.openmvs(cast(StageContext, Stub())) == tmp_path / "atlas.obj"
    assert [cmd[0] for cmd in commands] == [
        "colmap",
        "InterfaceCOLMAP",
        "DensifyPointCloud",
        "ReconstructMesh",
        "RefineMesh",
        "TextureMesh",
    ]
    assert commands[0][1] == "image_undistorter"
    assert commands[0][commands[0].index("--output_path") + 1] == str(tmp_path)
    assert "8192" in commands[-1]
