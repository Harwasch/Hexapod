"""The split mesh build: depth maps on a GPU, the rest without one, one stage throughout."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from test_mesh_lods import fake_openmvs
from test_modal_adapter import request as any_request

import fill_depth
import live
import mesh_split
import model_scan
import remote
import stages  # noqa: F401 - registers the implementations
from adapters import LocalTransfer
from artifacts import ArtifactDecl
from cloud import StageRequest
from contracts import StageContext
from modal_adapter import MESH_CPU_TIER, ModalAdapter
from recipe import load_recipe


def request(**params: Any) -> StageRequest:
    return replace(
        any_request(),
        impl="textured_mesh_lods",
        tier="l4",
        params={"refine": False, **params},
        inputs={"frames": "k/frames", "poses": "k/poses", "lidar.npz": "k/lidar.npz"},
        outputs_key="k/out/1",
        checkpoint_key="k/checkpoint",
    )


class Transfer:
    def __init__(self) -> None:
        self.deleted: list[str] = []

    def delete(self, key: str) -> None:
        self.deleted.append(key)

    def exists(self, key: str) -> bool:
        return False

    def put(self, key: str, source: Path) -> int:
        return 0


class Call:
    def __init__(self, error: BaseException | None = None) -> None:
        self.error = error
        self.cancelled = False

    def get(self, timeout: float) -> dict[str, Any]:
        if self.error is not None:
            raise self.error
        clock = {"containerCall": 1, "containerStartedAt": 100.0, "remoteFinishedAt": 100.0}
        return {"metrics": clock, "uploadedBytes": 7}

    def cancel(self, terminate_containers: bool = False) -> None:
        self.cancelled = terminate_containers


class Depth:
    def __init__(self, call: Call) -> None:
        self.call = call
        self.asked: list[StageRequest] = []

    def spawn(self, document: dict[str, Any]) -> Call:
        self.asked.append(StageRequest.from_dict(document))
        return self.call


def test_the_stage_gets_its_depth_maps_as_an_input_and_leaves_none_behind(
    capsys: pytest.CaptureFixture[str],
) -> None:
    transfer, depth, finished = Transfer(), Depth(Call()), []

    def finish(document: dict[str, Any]) -> dict[str, Any]:
        assert not transfer.deleted
        finished.append(StageRequest.from_dict(document))
        return {"metrics": {"lods": 2, "remoteEnteredAt": 9e9}, "summary": "s"}

    original = request()
    result = mesh_split.run(original.to_dict(), transfer, depth, finish)  # type: ignore[arg-type]
    asked, rest = depth.asked[0], finished[0]
    assert asked.impl == "mesh_depth" and set(asked.inputs) == {"frames", "poses"}
    assert asked.outputs_key != original.outputs_key
    assert asked.checkpoint_key != original.checkpoint_key
    assert rest.inputs == {**original.inputs, "dmaps": f"{asked.outputs_key}/dmaps"}
    assert replace(rest, inputs=original.inputs) == original
    assert transfer.deleted == [asked.outputs_key]
    metrics = result["metrics"]
    assert metrics["lods"] == 2 and metrics["remoteTier"] == MESH_CPU_TIER
    assert metrics["remoteEnteredAt"] < 9e9 and metrics["depthBytes"] == 7
    shown = live.latest(capsys.readouterr().out)["model"]
    assert shown["phase"] == "mesh" and shown["done"] == 2


@pytest.mark.parametrize(
    ("error", "raised"), [(TimeoutError(), RuntimeError), (ValueError("no GPU"), ValueError)]
)
def test_a_failed_depth_call_is_cancelled_and_cleaned_up(
    error: Exception, raised: type[Exception]
) -> None:
    transfer, call = Transfer(), Call(error)
    # Not the builtin TimeoutError: the adapter reads that as a call still running.
    with pytest.raises(raised):
        mesh_split.run(request().to_dict(), transfer, Depth(call), dict)  # type: ignore[arg-type]
    assert call.cancelled and transfer.deleted == ["k/out/1-depth"]


def test_a_call_modal_restarted_reuses_the_depth_maps(tmp_path: Path) -> None:
    bucket, depth = LocalTransfer(tmp_path / "bucket"), Depth(Call())
    (tmp_path / "dmaps").mkdir()
    (tmp_path / "dmaps/depth0000.dmap").write_bytes(b"depth")
    bucket.put("k/out/1-depth/dmaps", tmp_path / "dmaps")

    def interrupted(_: dict[str, Any]) -> dict[str, Any]:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        mesh_split.run(request().to_dict(), bucket, depth, interrupted)
    assert bucket.exists("k/out/1-depth/dmaps")
    result = mesh_split.run(request().to_dict(), bucket, depth, lambda _: {"metrics": {}})
    assert len(depth.asked) == 1
    # Still billed for the one that ran.
    assert result["metrics"]["depthBytes"] == 7 and "depthBilledS" in result["metrics"]
    assert not bucket.exists("k/out/1-depth")


def context(root: Path, impl: str, params: dict[str, Any], **inputs: Path) -> StageContext:
    produced = "dmaps" if impl == "mesh_depth" else "real"
    (root / "work").mkdir(parents=True)
    return StageContext(
        recipe="photo-mesh",
        run_id="test",
        stage_id="mesh",
        impl=impl,
        params=params,
        attempt=1,
        gpu_tier="l4",
        out_dir=root / "out",
        work_dir=root / "work",
        checkpoint_dir=root / "checkpoint",
        log_path=root / "log.txt",
        checkpoint_key="key",
        attempts_path=root / "attempts.json",
        _inputs={"frames": root / "frames", "poses": root / "poses", **inputs},
        _produces={produced: ArtifactDecl(produced, kind="dir")},
    )


def test_together_the_two_containers_run_the_commands_one_did(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ran: list[list[str]] = []

    def run(ctx: StageContext, argv: list[str], **_: object) -> None:
        ran.append(argv)
        if argv[1] == "image_undistorter":
            (ctx.work_dir / "sparse").mkdir()
            (ctx.work_dir / "sparse/points3D.bin").write_bytes(bytes(8))
        if argv[0] == "InterfaceCOLMAP":  # it misreads a binary file of no points
            assert (ctx.work_dir / "sparse/points3D.txt").read_text() == ""
        if argv[0] == "DensifyPointCloud" and "--geometric-iters" not in argv:
            (ctx.work_dir / "depth0000.dmap").write_bytes(b"depth")
        if argv[0] == "ReconstructMesh":
            assert (ctx.work_dir / "depth0000.dmap").read_bytes() == b"depth"
            (ctx.work_dir / "surface.ply").write_bytes(b"ply")

    filled: list[Path] = []

    def fill(dense: Path, *_: object, **__: object) -> dict[str, int]:
        filled.append(dense)
        return {}

    monkeypatch.setattr(StageContext, "run", run)
    monkeypatch.setattr(fill_depth, "fill", fill)
    np.savez(tmp_path / "lidar.npz", nothing=np.zeros(1))
    params = dict(next(s for s in load_recipe("photo-mesh").stages if s.id == "mesh").params)
    lidar = {"lidar.npz": tmp_path / "lidar.npz"}

    model_scan.openmvs(context(tmp_path / "one", "textured_mesh_lods", params, **lidar))
    whole, ran[:] = list(ran), []

    gpu = context(tmp_path / "gpu", "mesh_depth", params)
    assert model_scan.depth(gpu).metrics == {"depthMaps": 1}
    on_gpu, ran[:] = list(ran), []
    cpu = context(
        tmp_path / "cpu", "textured_mesh_lods", params, dmaps=gpu.output("dmaps"), **lidar
    )
    model_scan.openmvs(cpu)

    def plain(argv: list[str], root: str) -> list[str]:
        """Without the device and this container's own paths."""
        kept = [a.replace(str(tmp_path / root), "") for a in argv]
        if "--cuda-device" in kept:
            at = kept.index("--cuda-device")
            del kept[at : at + 2]
        return kept

    assert [plain(a, "gpu") for a in on_gpu] == [plain(a, "one") for a in whole[:3]]
    # The undistortion again, then everything after the depth maps, none of it on a GPU.
    rest = whole[:2] + whole[3:]
    assert [plain(a, "cpu") for a in ran] == [plain(a, "one") for a in rest]
    for argv in ran:
        if argv[0] in ("DensifyPointCloud", "ReconstructMesh", "TextureMesh"):
            assert argv[argv.index("--cuda-device") + 1] == "-2"
    assert filled == [tmp_path / "one" / "work", tmp_path / "cpu" / "work"]
    steps = [
        json.loads(line.split(live.MODEL_TAG, 1)[1])
        for line in cpu.log_path.read_text().splitlines()
        if live.MODEL_TAG in line
    ]
    done = [step["done"] for step in steps if step["phase"] == "mesh"]
    assert done == sorted(done) and done[0] == 2


def test_every_surface_command_knows_when_there_is_no_gpu(tmp_path: Path) -> None:
    """The areas and the retry in one piece are built from the same command."""
    maps = context(tmp_path / "cpu", "textured_mesh_lods", {}, dmaps=tmp_path)
    assert model_scan._surface(maps, "area0.mvs", 9)[-2:] == ["--cuda-device", "-2"]
    alone = context(tmp_path / "gpu", "textured_mesh_lods", {})
    assert "--cuda-device" not in model_scan._surface(alone, "area0.mvs", 9)


def test_a_whole_split_build_through_the_code_the_containers_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_openmvs(monkeypatch, faces=200_000)
    fake, estimated = StageContext.run, []

    def run(ctx: StageContext, argv: list[str]) -> None:
        fake(ctx, argv)
        if argv[0] == "DensifyPointCloud" and "--geometric-iters" not in argv:
            estimated.append(ctx.impl)
            (ctx.work_dir / "depth0000.dmap").write_bytes(b"depth")
        if argv[0] == "ReconstructMesh":
            assert (ctx.work_dir / "depth0000.dmap").read_bytes() == b"depth"
            (ctx.work_dir / "surface.ply").write_bytes(b"ply\nelement face 200000\nend_header\n")

    monkeypatch.setattr(StageContext, "run", run)
    bucket = LocalTransfer(tmp_path / "bucket")
    for name in ("frames", "poses"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "one").write_bytes(b"1")
        bucket.put(f"k/{name}", tmp_path / name)

    def container(name: str) -> Any:
        return lambda document: remote.execute(
            StageRequest.from_dict(document), bucket, tmp_path / name
        ).to_dict()

    class Gpu:
        def spawn(self, document: dict[str, Any]) -> Any:
            outcome = container("gpu")(document)
            assert bucket.exists("k/out/1-depth/dmaps")
            return SimpleNamespace(get=lambda timeout: outcome)

    asked = replace(
        request(surface_triangles=200_000),
        inputs={"frames": "k/frames", "poses": "k/poses"},
        produces=(ArtifactDecl("real", kind="dir"),),
    )
    result = mesh_split.run(asked.to_dict(), bucket, Gpu(), container("cpu"))
    assert estimated == ["mesh_depth"]
    assert result["metrics"]["lods"] == 2 and result["metrics"]["depthBytes"] == 5
    bucket.get("k/out/1", tmp_path / "home")
    assert (tmp_path / "home/real/real.json").is_file()
    assert not bucket.exists("k/out/1-depth")


def test_refinement_is_refused_without_a_gpu(tmp_path: Path) -> None:
    ctx = context(tmp_path, "textured_mesh_lods", {"refine": True}, dmaps=tmp_path)
    with pytest.raises(ValueError, match="needs the GPU"):
        model_scan.openmvs(ctx)


class NotFoundError(Exception):
    pass


class Function:
    def __init__(self, missing: bool = False) -> None:
        self.missing = missing

    def spawn(self, _: dict[str, Any]) -> Any:
        if self.missing:
            raise NotFoundError
        return type("Spawned", (), {"object_id": "fc-1"})()


@pytest.mark.parametrize(
    ("split", "asked_for", "missing", "expected"),
    [
        (False, request(), False, ["mesh_l4"]),
        (True, request(), False, ["mesh_split"]),
        (True, request(refine=True), False, ["mesh_l4"]),
        (True, request(focus={"center": [0, 0, 0], "radiusM": 1}), False, ["mesh_l4"]),
        (True, replace(request(), impl="textured_mesh"), False, ["mesh_l4"]),
        (True, request(), True, ["mesh_split", "mesh_l4"]),
    ],
)
def test_only_a_build_that_can_do_without_a_gpu_is_split_and_only_when_asked(
    split: bool, asked_for: StageRequest, missing: bool, expected: list[str]
) -> None:
    asked: list[str] = []

    def lookup(name: str) -> Function:
        asked.append(name)
        return Function(missing and name == "mesh_split")

    adapter = ModalAdapter("twin", mesh_split=split)
    adapter._function = lookup  # type: ignore[assignment,method-assign]
    adapter.submit(asked_for)
    assert asked == expected


def test_a_split_build_costs_its_cpu_time_plus_the_gpu_it_borrowed() -> None:
    adapter = ModalAdapter("twin", mesh_split=True)
    finished = {
        "metrics": {
            "containerCall": 1,
            "containerStartedAt": 1000.0,
            "remoteFinishedAt": 4600.0,
            "remoteTier": MESH_CPU_TIER,
            "depthTier": "l4",
            "depthBilledS": 360.0,
        }
    }
    call = type("Done", (), {"object_id": "fc-1", "get": lambda self, timeout: finished})()
    adapter._function = lambda _: type("F", (), {"spawn": lambda self, _: call})()  # type: ignore[assignment,method-assign]
    handle = adapter.submit(request())
    adapter._calls[handle.id].started_at -= 4000
    poll = adapter.poll(handle)
    cpu, gpu = adapter.rate(MESH_CPU_TIER), adapter.rate("l4")
    assert cpu is not None and gpu is not None
    assert poll.tier == MESH_CPU_TIER and poll.billed_s == pytest.approx(3600)
    assert poll.extra_usd == pytest.approx(gpu.usd_per_hour / 10)
    assert cpu.usd_per_hour + poll.extra_usd < gpu.usd_per_hour / 2
