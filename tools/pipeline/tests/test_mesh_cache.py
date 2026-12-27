from pathlib import Path

import pytest

import mesh_cache as cache
from adapters import LocalTransfer
from plan import plan_recipe
from recipe import load_recipe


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
        "depth0000.dmap",
        "high.ply",
        "atlas.obj",
        "atlas.mtl",
        "atlas.png",
        "neighbors.txt",
        "quality.json",
    ):
        p = root / name
        p.parent.mkdir(exist_ok=True, parents=True)
        p.write_text(name)
    receipt = cache.save(storage, root, "a" * 64, None, 1)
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
    next_gen = cache.save(storage, dest, "a" * 64, receipt, 2)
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
    ctx = context(tmp_path, _reference={"source": "a" * 64})
    cmd = cache.registration(ctx)
    assert cmd and "register" in cmd
    assert cmd[cmd.index("--reference-poses") + 1] == str(ctx.work_dir / "reference/sparse")
    assert cmd[cmd.index("--poses") + 1] == str(ctx.input("poses"))
