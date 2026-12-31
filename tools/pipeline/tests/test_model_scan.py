import json
import subprocess
from pathlib import Path
from typing import Any, cast

import numpy as np
import pytest
from PIL import Image

import arkit_ingest
import capture_bundle
import model_scan
import sfm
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
        attempt = 1

        def log(self, message: str) -> None:
            pass

        def input(self, name: str) -> Path:
            return tmp_path / name

        def param(self, name: str, default: Any = None) -> Any:
            return default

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
    # model-reconstruct keeps full-resolution depth, refinement and texture.
    for command in commands[2], commands[4], commands[5]:
        assert command[command.index("--resolution-level") + 1] == "0"


def test_fast_surface_is_capped_as_built_and_fills_holes_before_fusing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import numpy as np

    import fill_depth

    np.savez(tmp_path / "lidar.npz", empty=np.zeros(1))
    steps: list[Any] = []
    params: dict[str, Any] = {
        "fill_lidar": True,
        "surface_triangles": 1_000_000,
        "refine": False,
        "threads": 8,
    }

    class Stub:
        work_dir = tmp_path
        attempt = 1

        def log(self, message: str) -> None:
            pass

        def has_input(self, name: str) -> bool:
            return (tmp_path / name).exists()

        def input(self, name: str) -> Path:
            return tmp_path / name

        def param(self, name: str, default: Any = None) -> Any:
            return params.get(name, default)

        def run(self, argv: list[str]) -> None:
            steps.append(argv)
            if argv[0] == "ReconstructMesh":
                (tmp_path / "surface.ply").write_text("surface")

    def fill(*_: Any, threads: int = 1) -> dict[str, float]:
        steps.append(["fill"])
        return {}

    monkeypatch.setattr(fill_depth, "fill", fill)
    model_scan.openmvs(cast(StageContext, Stub()))
    assert [step[0] for step in steps] == [
        "colmap",
        "InterfaceCOLMAP",
        "DensifyPointCloud",
        "fill",
        "DensifyPointCloud",
        "ReconstructMesh",
        "TextureMesh",
    ]
    estimate, fuse, surface = steps[2], steps[4], steps[5]
    assert estimate[estimate.index("--fusion-mode") + 1] == "1"
    # The fusing run loads the filled maps: no new estimate, no second filter.
    assert "--fusion-mode" not in fuse
    assert fuse[fuse.index("--geometric-iters") + 1] == "0"
    assert fuse[fuse.index("--postprocess-dmaps") + 1] == "0"
    assert surface[surface.index("--target-face-num") + 1] == "1000000"
    assert surface[-2:] == ["--max-threads", "8"]
    assert (tmp_path / "high.ply").read_text() == "surface"

    # A phone without LiDAR takes the plain path; refinement keeps the triangle ceiling.
    (tmp_path / "lidar.npz").unlink()
    params["refine"] = True
    steps.clear()
    model_scan.openmvs(cast(StageContext, Stub()))
    assert [step[0] for step in steps].count("DensifyPointCloud") == 1
    refine = steps[4]
    assert refine[0] == "RefineMesh" and refine[refine.index("--max-face-area") + 1] == "0"


@pytest.mark.parametrize("fails", [False, True])
def test_the_surface_is_built_in_areas_or_whole_when_an_area_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fails: bool
) -> None:
    import subprocess

    import numpy as np
    from test_surface_areas import cloud

    import lidar_surface
    import surface_areas

    square = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]], np.float32)
    points = np.random.default_rng(1).uniform(size=(4000, 3)) * [1, 1, 0.01]
    monkeypatch.setattr(surface_areas, "sample", lambda _: points)
    cloud(tmp_path / "dense.ply", points, 2 + np.arange(len(points)) % 3)
    steps: list[list[str]] = []
    lines: list[str] = []
    params: dict[str, Any] = {"areas": 4, "surface_triangles": 1000, "refine": False, "threads": 8}

    class Stub:
        work_dir = tmp_path
        attempt = 1

        def log(self, message: str) -> None:
            lines.append(message)

        def has_input(self, _: str) -> bool:
            return False

        def input(self, name: str) -> Path:
            return tmp_path / name

        def param(self, name: str, default: Any = None) -> Any:
            return params.get(name, default)

        def run(self, argv: list[str]) -> None:
            steps.append(argv)
            if argv[0] != "ReconstructMesh":
                return
            target = (tmp_path / argv[3]).with_suffix(".ply")
            if "-p" in argv:
                assert (tmp_path / argv[argv.index("-p") + 1]).stat().st_size > 1000
            if fails and target.name == "area2.ply":
                raise subprocess.CalledProcessError(1, argv)
            lidar_surface.write_ply(target, square, np.array([[0, 1, 2], [0, 2, 3]], np.int32))

    model_scan.openmvs(cast(StageContext, Stub()))
    surfaces = [step for step in steps if step[0] == "ReconstructMesh"]
    parts = [step for step in surfaces if "-p" in step]
    given = [int(step[step.index("--target-face-num") + 1]) for step in parts]
    names = {step[3] for step in parts}
    if fails:  # An area that had not started when another failed never does.
        assert "area2.mvs" in names and sum(given) <= 1000
    else:
        assert names == {f"area{n}.mvs" for n in range(4)} and 990 < sum(given) <= 1000
    for step in parts:
        assert step[step.index("--max-threads") + 1] == "2"
        assert (tmp_path / step[step.index("--import-roi-file") + 1]).exists()
    assert len(surfaces) == len(names) + fails
    assert any("one piece" in line for line in lines) == fails
    assert steps[-1][0] == "TextureMesh"
    assert (tmp_path / "high.ply").exists()

    assert not list(tmp_path.glob("cloud*.ply"))

    # On a machine that holds one area at a time each gets all of it.
    if not fails:
        monkeypatch.setattr(surface_areas, "MEMORY_BYTES", 6)
        steps.clear()
        model_scan.openmvs(cast(StageContext, Stub()))
        parts = [step for step in steps if "-p" in step]
        assert [step[step.index("--max-threads") + 1] for step in parts] == ["8"] * 4
    monkeypatch.undo()

    # RefineMesh wants the whole surface.
    params["refine"] = True
    steps.clear()
    model_scan.openmvs(cast(StageContext, Stub()))
    assert not [step for step in steps if "-p" in step]


def test_a_joined_surface_the_texture_step_refuses_is_built_whole(tmp_path: Path) -> None:
    import subprocess

    steps: list[str] = []

    class Stub:
        work_dir = tmp_path

        def log(self, _: str) -> None:
            pass

        def param(self, _: str, default: Any = None) -> Any:
            return default

        def run(self, argv: list[str]) -> None:
            steps.append(argv[0])
            if argv[0] == "ReconstructMesh":
                (tmp_path / "surface.ply").write_text("whole")
            elif (tmp_path / "high.ply").read_text() != "whole":
                raise subprocess.CalledProcessError(134, argv)

    ctx = cast(StageContext, Stub())
    (tmp_path / "high.ply").write_text("joined")
    with pytest.raises(subprocess.CalledProcessError):
        model_scan.texture(ctx, ["TextureMesh"])
    (tmp_path / model_scan.JOINED).touch()
    model_scan.texture(ctx, ["TextureMesh"])
    assert steps == ["TextureMesh", "TextureMesh", "ReconstructMesh", "TextureMesh"]
    assert not (tmp_path / model_scan.JOINED).exists()


def test_mesh_reports_real_commands_and_publishes_native_glb(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    import live
    import live_payload
    from artifacts import ArtifactDecl

    commands: list[tuple[str, int, int]] = []

    def run(ctx: StageContext, argv: list[str]) -> None:
        phase = live.latest(ctx.log_path.read_text())["model"]
        commands.append((phase["phase"], phase["done"], phase["total"]))
        if argv[0] == "blender":
            (ctx.output("scene") / "native.glb").write_bytes(b"glTF-native")
        if argv[0] == "gltfpack":
            Path(argv[argv.index("-o") + 1]).write_bytes(b"compressed")
        if "refine.py" in argv[1]:
            scores = ctx.output("scene") / "scores"
            scores.mkdir()
            (scores / "iterations.jsonl").write_text('{"psnr":30,"lpips":0.1}')

    monkeypatch.setattr(StageContext, "run", run)
    ctx = StageContext(
        recipe="model-reconstruct",
        run_id="test",
        stage_id="mesh",
        impl="textured_mesh",
        params={},
        attempt=2,
        gpu_tier="l4",
        out_dir=tmp_path / "out",
        work_dir=tmp_path,
        checkpoint_dir=tmp_path / "checkpoint",
        log_path=tmp_path / "log.txt",
        checkpoint_key="key",
        attempts_path=tmp_path / "attempts.json",
        _inputs={key: tmp_path / key for key in ("frames", "poses", "holdout")},
        _produces={
            "scene": ArtifactDecl("scene", kind="dir"),
            "model.glb": ArtifactDecl("model.glb"),
        },
    )
    model_scan.reconstruct(ctx)
    assert commands == [
        *(("mesh", i, 5) for i in range(5)),
        ("texture", 0, 1),
        ("materials", 0, 1),
        *(("export", i, 5) for i in range(5)),
    ]
    assert ctx.output("model.glb").read_bytes() == b"glTF-native"

    class Transfer:
        def get(self, key: str, target: Path) -> int:
            assert key == "key/live/telemetry.json"
            target.write_bytes((ctx.checkpoint_dir / "live/telemetry.json").read_bytes())
            return target.stat().st_size

    request = SimpleNamespace(impl=ctx.impl, params={}, checkpoint_key="key", checkpoint_every_s=60)
    assert live_payload.Poller().poll(request, Transfer(), tmp_path, 0) == [
        ("model", {"phase": "export", "done": 4, "total": 5, "attempt": 2})
    ]


def test_quick_build_paints_the_lidar_surface_without_photo_depth(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import lidar_surface

    steps: list[str] = []
    asked: dict[str, Any] = {}

    class Stub:
        work_dir = tmp_path
        attempt = 1

        def log(self, message: str) -> None:
            pass

        def has_input(self, name: str) -> bool:
            return (tmp_path / name).exists()

        def input(self, name: str) -> Path:
            return tmp_path / name

        def param(self, name: str, default: Any = None) -> Any:
            return {"surface": "lidar", "fill_lidar": True}.get(name, default)

        def run(self, argv: list[str]) -> None:
            steps.append(argv[0])
            if argv[0] == "InterfaceCOLMAP":
                (tmp_path / "scene.mvs").write_text("scene")
            if argv[0] == "TextureMesh":
                assert (tmp_path / argv[1]).read_text() == "scene"
                assert (tmp_path / argv[3]).read_text() == "surface"

    def build(poses: Path, lidar: Path, target: Path, **options: Any) -> dict[str, int]:
        asked.update(options)
        target.write_text("surface")
        return {"faces": 1}

    monkeypatch.setattr(lidar_surface, "build", build)
    with pytest.raises(ValueError, match="LiDAR"):
        model_scan.openmvs(cast(StageContext, Stub()))
    (tmp_path / "lidar.npz").write_text("planes")
    model_scan.openmvs(cast(StageContext, Stub()), measured=0.97)
    assert steps == ["colmap", "InterfaceCOLMAP", "TextureMesh"]
    # The cameras' size, so the painted surface and the photos fit each other.
    assert asked["scale"] == 0.97


@pytest.mark.skipif(not sfm.colmap_available(), reason="colmap is not on this machine")
def test_the_phones_own_cameras_reach_openmvs_as_a_model_without_points(tmp_path: Path) -> None:
    """InterfaceCOLMAP reads memory it never wrote when a binary model has no points."""
    (tmp_path / "frames").mkdir()
    frames = []
    for i in range(3):
        Image.new("RGB", (64, 48), (i * 80, 90, 120)).save(
            tmp_path / "frames" / f"frame_{i:08d}.jpg"
        )
        transform = np.eye(4)
        transform[0, 3] = i / 10
        frames.append(
            {
                "index": i,
                "transform": transform.ravel().tolist(),
                "intrinsics": [60.0 + i, 0, 32, 0, 60.0 + i, 24, 0, 0, 1],
                "imageWidth": 64,
                "imageHeight": 48,
            }
        )
    arkit_ingest.tracked_model(frames, tmp_path / "poses", ".jpg")
    (tmp_path / "lidar.npz").write_text("planes")
    (tmp_path / "work").mkdir()

    class ReachedError(Exception):
        pass

    class Stub:
        work_dir = tmp_path / "work"
        attempt = 1

        def log(self, message: str) -> None:
            pass

        def has_input(self, name: str) -> bool:
            return (tmp_path / name).exists()

        def input(self, name: str) -> Path:
            return tmp_path / name

        def param(self, name: str, default: Any = None) -> Any:
            return {"surface": "lidar"}.get(name, default)

        def run(self, argv: list[str]) -> None:
            if "InterfaceCOLMAP" in argv[0]:
                (said,) = self.work_dir.rglob("points3D.txt")
                assert said.read_text() == ""
                raise ReachedError
            subprocess.run(argv, check=True, capture_output=True, cwd=self.work_dir)

    with pytest.raises(ReachedError):
        model_scan.openmvs(cast(StageContext, Stub()))


def test_a_model_with_points_keeps_them(tmp_path: Path) -> None:
    (tmp_path / "points3D.bin").write_bytes(bytes([1, *bytes(70)]))
    model_scan._say_no_points(tmp_path)
    assert not (tmp_path / "points3D.txt").exists()
