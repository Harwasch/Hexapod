from pathlib import Path

import pytest

import mesh_cache as cache
from adapters import LocalTransfer
from plan import plan_recipe
from recipe import load_recipe

SOURCE = "c" * 32 + "-" + "a" * 64


def test_cache_plan_omits_archive_and_solve() -> None:
    recipe = load_recipe("photo-mesh")
    assert len(cache.plan(recipe, {}).stages) == 3
    hit = cache.plan(recipe, {"mesh": {"_reuse": {"id": "test"}}})
    assert not hit.inputs
    (stage,) = plan_recipe(hit).stages
    assert stage.id == "mesh" and stage.gpu and stage.gpu.tier == "l4"
    assert not stage.inputs


def test_keys_and_expiry() -> None:
    args = ["archive", [12, 18], {"fx": 20}, {"mvs": 2}, {"depth": 1}]
    key = cache.digest(args)
    for i in range(len(args)):
        assert cache.digest([*args[:i], "changed", *args[i + 1 :]]) != key
    assert cache.valid({"source": key, "created": 1}, key, 30, 30 * 86400)
    assert not cache.valid({"source": key, "created": 1}, key, 30, 30 * 86400 + 1)
    assert not cache.valid({"source": key, "created": 1}, "changed", 30, 2)


def test_private_generation_verified_and_selective(tmp_path: Path) -> None:
    storage = LocalTransfer(tmp_path / "bucket")
    root = tmp_path / "root"
    for name in (
        "images/a.jpg",
        "sparse/images.bin",
        "poses/poses.json",
        "dense.mvs",
        "dense.ply",
        "visibility.npz",
        "depth0000.dmap",
        "high.ply",
        "atlas.obj",
        "atlas.mtl",
        "atlas.png",
        "neighbors.txt",
        "quality.json",
        "size.json",
    ):
        p = root / name
        p.parent.mkdir(exist_ok=True, parents=True)
        p.write_text(name)
    receipt = cache.save(storage, root, SOURCE, None, 1)
    # Deleting the scan deletes everything under its capture's own prefix.
    kept = [p.relative_to(storage.root).as_posix() for p in storage.root.rglob("*") if p.is_file()]
    assert kept and all(key.startswith("mesh-cache/" + "c" * 32 + "-") for key in kept)
    dest = tmp_path / "new"
    cache.restore(storage, dest, receipt, "texture")
    assert (dest / "high.ply").read_text() == "high.ply"
    assert (dest / "images/a.jpg").is_file()
    assert not (dest / "depth0000.dmap").exists()
    assert not (dest / "atlas.png").exists()
    cache.restore(storage, tmp_path / "area", receipt, "area")
    assert (tmp_path / "area/atlas.png").is_file()
    assert not (root / "real").exists()
    (dest / "high.ply").write_text("improved")
    (dest / "atlas.obj").write_text("updated")
    (dest / "atlas.mtl").write_text("mtl")
    (dest / "atlas.png").write_text("page")
    next_gen = cache.save(storage, dest, SOURCE, receipt, 2)
    cache.restore(storage, tmp_path / "next", next_gen, "detail")
    assert (tmp_path / "next/high.ply").read_text() == "improved"
    assert next_gen["created"] == receipt["created"]
    next((storage.root / receipt["surface"]).rglob("high.ply")).write_text("broken")
    with pytest.raises(ValueError, match="integrity"):
        cache.restore(storage, tmp_path / "bad", receipt, "texture")
    with pytest.raises(ValueError):
        cache.restore(storage, tmp_path / "bad", {**receipt, "core": "../outside"}, "detail")


def test_revisit_only_registers_against_the_fixed_reference(tmp_path: Path) -> None:
    from test_mesh_lods import context

    ctx = context(tmp_path)
    assert cache.registration(ctx) is None
    ctx = context(tmp_path, _reference={"source": SOURCE})
    cmd = cache.registration(ctx)
    assert cmd and "register" in cmd
    assert cmd[cmd.index("--reference-poses") + 1] == str(ctx.work_dir / "reference/sparse")
    assert cmd[cmd.index("--poses") + 1] == str(ctx.input("poses"))


def test_two_remote_jobs_share_private_bytes_not_outputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json
    from dataclasses import replace

    from test_mesh_lods import fake_openmvs
    from test_remote import request_for

    import remote
    from artifacts import ArtifactDecl

    store = LocalTransfer(tmp_path / "objects")
    calls = fake_openmvs(monkeypatch, faces=100)

    def seed(root: Path) -> None:
        for name in (
            "images/0.jpg",
            "sparse/images.bin",
            "dense.mvs",
            "dense.ply",
            "visibility.npz",
            "depth0000.dmap",
            "neighbors.txt",
        ):
            p = root / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(name)
        (root / "quality.json").write_text(json.dumps({"0.jpg": {"sharpness": 2}}))

    monkeypatch.setattr(cache, "quality", seed)
    for name in ("frames", "poses"):
        p = store.root / name / "0"
        p.parent.mkdir(parents=True)
        p.write_text(name)
    auto = request_for(
        "textured_mesh_lods",
        produces=(ArtifactDecl("real", kind="dir"),),
        inputs={"frames": "frames", "poses": "poses"},
    )
    auto = replace(auto, params={"_mesh_source": SOURCE})
    result = remote.execute(auto, store, tmp_path / "auto")
    entry = json.loads(result.metrics["meshReceipt"])
    assert {p.name for p in (store.root / auto.outputs_key).iterdir()} == {"real"}
    calls.clear()
    hit = replace(
        auto,
        impl="refine_mesh_lods",
        inputs={},
        outputs_key="next/out",
        run_id="next",
        params={"_mesh_source": SOURCE, "_reuse": entry, "improve": "texture"},
    )
    remote.execute(hit, store, tmp_path / "hit")
    assert [c[0] for c, _ in calls] == ["TextureMesh", "gltfpack"]
    assert not (tmp_path / "hit/work/dense.ply").exists()


def test_depth_samples_confirm_visibility_in_the_capture_frame(tmp_path: Path) -> None:
    import struct

    import numpy as np

    path = tmp_path / "depth0001.dmap"
    name = b"images/one.jpg"
    path.write_bytes(
        struct.pack("<2sBB4IffH", b"DR", 1, 0, 2, 2, 2, 2, 0.1, 5, len(name))
        + name
        + struct.pack("<III", 2, 1, 2)
        + np.stack([np.eye(3)] * 2).astype("<f8").tobytes()
        + struct.pack("<3d4f", 1, 0, 0, 2, 0, 0, 0)
    )
    image, samples = cache.visible_samples(path)
    assert image == "one.jpg"
    np.testing.assert_array_equal(samples, [[1, 0, 2]])
