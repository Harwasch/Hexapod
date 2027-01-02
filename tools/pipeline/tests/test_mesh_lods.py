"""photo-mesh's mesh stage: OpenMVS commands, LOD budgets, one coarse atlas, focus crop."""

from __future__ import annotations

import dataclasses
import gzip
import json
import struct
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import Image

import detail_blocks
import focus_region
import live
import mesh_lods
import paint_gaps
import true_scale
from artifacts import ArtifactDecl
from contracts import StageContext
from errors import QualityGateError
from plan import plan_recipe, remote_only
from recipe import load_recipe
from scripts.make_blocks_room import build as build_room


def glb(path: Path, triangles: int) -> None:
    document = {
        "asset": {"version": "2.0"},
        "accessors": [{"count": 3 * triangles}, {"count": 10}],
        "meshes": [{"primitives": [{"indices": 0, "attributes": {"POSITION": 1}}]}],
    }
    text = json.dumps(document).encode()
    text += b" " * (-len(text) % 4)
    header = struct.pack("<4sII", b"glTF", 2, 20 + len(text))
    path.write_bytes(header + struct.pack("<I4s", len(text), b"JSON") + text)


def textured_obj(directory: Path, stem: str, pages: int, faces: int = 4) -> Path:
    """A strip of `faces` triangles along x, split over `pages` materials."""
    directory.mkdir(parents=True, exist_ok=True)
    lines = [f"mtllib {stem}.mtl\n"]
    for i in range(faces + 2):
        lines.append(f"v {i * 0.5} {i % 2} 0\n")
    lines += ["vt 0 0\n", "vt 1 0\n", "vt 1 1\n"]
    mtl = []
    for page in range(pages):
        name = f"{stem}_material_{page:02d}_map_Kd.png"
        Image.new("RGB", (64, 32), (page * 60, 10, 10)).save(directory / name)
        mtl += [f"newmtl material_{page:02d}", f"map_Kd {name}", ""]
    for face in range(faces):
        lines.append(f"usemtl material_{face % pages:02d}\n")
        lines.append(f"f {face + 1}/1 {face + 2}/2 {face + 3}/3\n")
    (directory / f"{stem}.mtl").write_text("\n".join(mtl))
    (directory / f"{stem}.obj").write_text("".join(lines))
    return directory / f"{stem}.obj"


def context(tmp_path: Path, **params: Any) -> StageContext:
    return StageContext(
        recipe="photo-mesh",
        run_id="test",
        stage_id="mesh",
        impl="textured_mesh_lods",
        params=params,
        attempt=1,
        gpu_tier="l4",
        out_dir=tmp_path / "out",
        work_dir=tmp_path / "work",
        checkpoint_dir=tmp_path / "checkpoint",
        log_path=tmp_path / "log.txt",
        checkpoint_key="key",
        attempts_path=tmp_path / "attempts.json",
        _inputs={key: tmp_path / key for key in ("frames", "poses")},
        _produces={"real": ArtifactDecl("real", kind="dir")},
    )


def fake_openmvs(
    monkeypatch: pytest.MonkeyPatch,
    faces: int,
    pages: int = 3,
    undershoot: list[float] | None = None,
) -> list[tuple[list[str], dict[str, Any]]]:
    """`undershoot`: per lod 1 pack, how many times the asked-for triangles gltfpack keeps
    (its -si is a target, not a bound); the last value repeats."""
    calls: list[tuple[list[str], dict[str, Any]]] = []
    decimated: list[float] = []
    packs: list[str] = []

    def run(ctx: StageContext, argv: list[str]) -> None:
        calls.append((argv, live.latest(ctx.log_path.read_text()).get("model", {})))
        work = ctx.work_dir
        if argv[0] == "RefineMesh":
            (work / "high.ply").write_bytes(
                f"ply\nformat binary_little_endian 1.0\nelement vertex 9\nelement face {faces}\n"
                "end_header\n".encode()
            )
        if argv[0] == "TextureMesh":
            stem = argv[argv.index("-o") + 1].removesuffix(".obj")
            textured_obj(work, stem, pages if stem == "atlas" else 2)
        if argv[0] == "TextureMesh" and "--decimate" in argv:
            decimated.append(float(argv[argv.index("--decimate") + 1]))
        if argv[0] == "gltfpack":
            ratio = float(argv[argv.index("-si") + 1]) if "-si" in argv else 1.0
            source = argv[argv.index("-i") + 1]
            ratio *= decimated[-1] if decimated and source.endswith("lod0.obj") else 1.0
            if undershoot and source.endswith("lod1.obj"):
                packs.append(source)
                ratio *= undershoot[min(len(packs), len(undershoot)) - 1]
            glb(Path(argv[argv.index("-o") + 1]), max(1, round(faces * ratio)))

    monkeypatch.setattr(StageContext, "run", run)
    return calls


def test_automatic_build_packs_a_coarse_level_and_a_bounded_fine_level(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = fake_openmvs(monkeypatch, faces=2_000_000)
    ctx = context(
        tmp_path,
        densify_resolution_level=1,
        refine_resolution_level=1,
        max_texture_size=4096,
        fine_texture=4096,
    )
    (tmp_path / "work").mkdir()
    mesh_lods.build(ctx)
    tools = [argv[0] for argv, _ in calls]
    assert tools == [
        "colmap",
        "InterfaceCOLMAP",
        "DensifyPointCloud",
        "ReconstructMesh",
        "RefineMesh",
        "TextureMesh",
        "TextureMesh",
        "gltfpack",
        "gltfpack",
    ]
    densify = calls[2][0]
    assert densify[densify.index("--resolution-level") + 1] == "1"
    texture = calls[5][0]
    assert texture[texture.index("--max-texture-size") + 1] == "4096"
    coarse = calls[6][0]
    # Decimated by TextureMesh to the coarse budget before texturing, into a small atlas.
    assert float(coarse[coarse.index("--decimate") + 1]) == pytest.approx(0.025)
    assert coarse[coarse.index("--max-texture-size") + 1] == "2048"
    # Phases map to the progress steps: mesh -> meshing, texture/export -> texturing.
    assert [phase.get("phase") for _, phase in calls] == [
        *["mesh"] * 5,
        "texture",
        *["export"] * 3,
    ]
    fine = calls[8][0]
    assert float(fine[fine.index("-si") + 1]) == pytest.approx(0.5)
    out = ctx.output("real")
    document = json.loads((out / "real.json").read_text())
    assert document["schema"] == "mesh-lods/1" and document["focus"] is None
    assert [(lod["lod"], lod["triangles"]) for lod in document["lods"]] == [
        (0, 50_000),
        (1, 1_000_000),
    ]
    assert document["lods"][0]["textureMax"] == 2048
    assert document["lods"][0]["bounds"] == [0, 0, 0, 2.5, 1, 0]
    # lod 0 has exactly one texture, a JPEG within the limit.
    mtl = (tmp_path / "work" / "lod0.mtl").read_text()
    assert mtl.count("map_Kd") == 1
    with Image.open(tmp_path / "work" / "lod0_0.jpg") as atlas:
        assert atlas.format == "JPEG" and max(atlas.size) <= 2048
    # lod 1 keeps its pages, converted to JPEG.
    assert (tmp_path / "work" / "lod1.mtl").read_text().count("map_Kd lod1_") == 3


def test_point_spacing_reaches_only_the_surface_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = fake_openmvs(monkeypatch, faces=100)
    (tmp_path / "work").mkdir()
    mesh_lods.build(context(tmp_path, point_spacing=4))
    spaced = [argv for argv, _ in calls if "--min-point-distance" in argv]
    assert [argv[0] for argv in spaced] == ["ReconstructMesh"]
    assert spaced[0][spaced[0].index("--min-point-distance") + 1] == "4.0"


def test_every_level_is_resized_by_the_lidar(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_openmvs(monkeypatch, faces=2_000_000)
    ctx = context(tmp_path, true_scale=True)
    lidar = tmp_path / "lidar.npz"
    with lidar.open("wb") as handle:
        np.savez(handle, none=np.zeros(1))
    ctx = dataclasses.replace(ctx, _inputs={**ctx._inputs, "lidar.npz": lidar})
    # The camera that painted these vertices must grow with them.
    from test_capture_bundle import frame

    import photo_poses

    row = frame()
    meta = tmp_path / "frames_meta.json"
    meta.write_text(
        json.dumps(
            dict(
                arkit=[row],
                frames=[{"name": "a.jpg"}],
                photoTrack=photo_poses.track([row], 0, "2026-12-30T00:00:00Z"),
            )
        )
    )
    ctx = dataclasses.replace(ctx, _inputs={**ctx._inputs, meta.name: meta})
    ctx.input("poses").mkdir()
    lens = dict(
        id=1,
        model="OPENCV",
        width=320,
        height=240,
        params=dict(fx=500, fy=510, cx=159, cy=121, k1=0.1, k2=-0.02, p1=0.001, p2=0.002),
    )
    image = dict(name="a.jpg", cameraId=1, points3D=20, qvec=[0, 1, 0, 0], tvec=[-1, 0, 0])
    (ctx.input("poses") / "poses.json").write_text(
        json.dumps(dict(images=[image], cameras=[lens], refinement={}))
    )
    size = {"factor": 1.1, "reason": None, "centre": [0.0, 0.0, 0.0]}
    monkeypatch.setattr(true_scale, "measure", lambda poses, lidar: size)
    (tmp_path / "work").mkdir()
    outcome = mesh_lods.build(ctx)
    document = json.loads((ctx.output("real") / "real.json").read_text())
    for level in document["lods"]:
        assert level["bounds"][4] == pytest.approx(1.1)
    assert json.loads(str(outcome.metrics["trueScale"])) == size
    saved = json.loads(gzip.decompress((ctx.output("real") / photo_poses.FILE).read_bytes()))
    assert saved["frames"][0]["pose"] == pytest.approx([1.1, 0, 0, 0, 0, 0, 1])
    assert saved["frames"][0]["lens"] == lens


@pytest.mark.parametrize(
    ("fit", "refused"),
    [
        ({"pairs": 400, "within2cm": 0.4}, True),
        ({"pairs": 400, "within2cm": 0.8}, False),
        ({"pairs": 5, "within2cm": 0.1}, False),
        (None, False),
    ],
)
def test_a_scan_whose_parts_do_not_fit_makes_no_finished_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fit: dict[str, Any] | None, refused: bool
) -> None:
    calls = fake_openmvs(monkeypatch, faces=2_000_000)
    size = {"factor": 1.0, "reason": "more than 10% off", "centre": [0, 0, 0], "surfaces": fit}
    monkeypatch.setattr(mesh_lods, "_true_size", lambda ctx: size)
    (tmp_path / "work").mkdir()
    ctx = context(tmp_path, min_surface_fit=0.55)
    if refused:
        with pytest.raises(QualityGateError, match="surface-fit"):
            mesh_lods.build(ctx)
        assert not calls
    else:
        mesh_lods.build(ctx)


def test_a_pack_over_its_triangle_ceiling_is_reduced_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # gltfpack keeps 1.4x what -si asked for, then lands within it on the second try.
    calls = fake_openmvs(monkeypatch, faces=2_000_000, undershoot=[1.4, 1.0])
    (tmp_path / "work").mkdir()
    ctx = context(tmp_path)
    mesh_lods.build(ctx)
    fine = [argv for argv, _ in calls if argv[0] == "gltfpack" and argv[2].endswith("lod1.obj")]
    ratios = [float(argv[argv.index("-si") + 1]) for argv in fine]
    assert len(ratios) == 2 and ratios[1] < ratios[0] / 1.4
    document = json.loads((ctx.output("real") / "real.json").read_text())
    assert document["lods"][1]["triangles"] <= mesh_lods.FINE_TRIANGLES


def test_a_pack_that_never_fits_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_openmvs(monkeypatch, faces=2_000_000, undershoot=[3.0, 10.0, 30.0])
    (tmp_path / "work").mkdir()
    with pytest.raises(ValueError, match="over its 1000000 triangle ceiling"):
        mesh_lods.build(context(tmp_path))
    fine = [argv for argv, _ in calls if argv[0] == "gltfpack" and argv[2].endswith("lod1.obj")]
    assert len(fine) == mesh_lods.PACK_TRIES
    assert not (tmp_path / "out" / "real" / "real.json").exists()


def test_a_small_mesh_publishes_only_the_coarse_level(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = fake_openmvs(monkeypatch, faces=30_000)
    (tmp_path / "work").mkdir()
    ctx = context(tmp_path)
    mesh_lods.build(ctx)
    coarse = next(argv for argv, _ in calls if "--decimate" in argv)
    assert coarse[coarse.index("--decimate") + 1] == "1.000000"
    document = json.loads((ctx.output("real") / "real.json").read_text())
    assert [lod["lod"] for lod in document["lods"]] == [0]


def test_focus_build_crops_to_the_sphere_as_one_finer_level(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = fake_openmvs(monkeypatch, faces=10, pages=1)
    (tmp_path / "work").mkdir()
    ctx = context(tmp_path, focus={"center": [1.0, 0.5, 0.0], "radiusM": 0.3}, focus_lod=2)
    monkeypatch.setattr(focus_region, "photos", lambda *_: (["a.jpg"], ["b.jpg"]))
    mesh_lods.build(ctx)
    assert not any("--decimate" in argv for argv, _ in calls)
    document = json.loads((ctx.output("real") / "real.json").read_text())
    assert document["focus"] == {"center": [1.0, 0.5, 0.0], "radiusM": 0.3}
    assert [lod["lod"] for lod in document["lods"]] == [2]
    crop = (tmp_path / "work" / "focus.obj").read_text()
    # Face centroids at x = 0.5, 1.0, 1.5, 2.0: only the one 0.17 m from the centre stays.
    assert crop.count("\nf ") == 1
    assert document["lods"][0]["bounds"][0] == pytest.approx(0.5)
    assert document["lods"][0]["bounds"][3] == pytest.approx(1.5)


def test_focus_with_no_surface_inside_fails(tmp_path: Path) -> None:
    obj = textured_obj(tmp_path, "atlas", 1)
    with pytest.raises(ValueError, match="no surface"):
        mesh_lods.crop_obj(obj, tmp_path / "out.obj", (np.array([50.0, 0, 0]), 1.0))


def test_single_atlas_remaps_each_page_into_its_cell(tmp_path: Path) -> None:
    obj = textured_obj(tmp_path, "atlas", 4)
    mesh_lods.single_atlas(obj, tmp_path / "one.obj", 256)
    lines = (tmp_path / "one.obj").read_text().splitlines()
    uvs = [tuple(map(float, line.split()[1:])) for line in lines if line.startswith("vt ")]
    # Face 1 is material 1: grid 2, column 1, row 0 (top) -> u in [0.5, 1], v in [0.5, 1].
    assert uvs[3:6] == [(0.5, 0.5), (1.0, 0.5), (1.0, 1.0)]
    # Face 2 is material 2: column 0, row 1 (bottom).
    assert uvs[6:9] == [(0.0, 0.0), (0.5, 0.0), (0.5, 0.5)]
    with Image.open(tmp_path / "one_0.jpg") as atlas:
        assert atlas.size == (256, 256)
        # Page 1 (red 60) sits in the top-right cell.
        pixel = atlas.getpixel((192, 64))
        assert isinstance(pixel, tuple) and pixel[0] == pytest.approx(60, abs=8)


def test_ply_face_count_and_glb_triangles(tmp_path: Path) -> None:
    (tmp_path / "m.ply").write_bytes(b"ply\nformat ascii 1.0\nelement face 12\nend_header\n")
    assert mesh_lods.ply_faces(tmp_path / "m.ply") == 12
    glb(tmp_path / "m.glb", 7)
    assert mesh_lods.glb_triangles(tmp_path / "m.glb") == 7


def test_photo_mesh_recipe_runs_frames_pose_then_mesh_on_the_l4_image() -> None:
    plan = plan_recipe(load_recipe("photo-mesh"))
    assert [(s.id, s.impl.name) for s in plan.stages] == [
        ("normalize", "phone_frames"),
        ("pose", "colmap"),
        ("quick", "quick_mesh_lods"),
        ("mesh", "textured_mesh_lods"),
    ]
    normalize, pose, quick, mesh = plan.stages
    assert quick.params["surface"] == "lidar" and normalize.params["lidar_between"]
    assert normalize.params["true_path"] and mesh.params["min_surface_fit"] == 0.60
    # The scan goes from storage to the machine that cuts it, not through the worker.
    assert remote_only(plan, "upload")
    assert normalize.params["capture_bundle"] and normalize.params["max_frames"] == 350
    assert pose.params["capture_bundle"] and pose.params["arkit_refine"]
    assert mesh.gpu is not None and mesh.gpu.tier == "l4"
    assert mesh.params["fill_lidar"] and mesh.params["refine"] is False
    assert mesh.params["true_scale"] and mesh.params["point_spacing"] == 4
    assert mesh.params["areas"] == 4
    assert mesh.params["surface_triangles"] == mesh.params["fine_triangles"] == 1_000_000
    assert "textured_mesh_lods" in live.MESH_IMPLS


def test_every_level_is_painted_and_no_texture_is_filled_with_orange(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = fake_openmvs(monkeypatch, faces=2_000_000)
    seen: list[int] = []

    def paint(data: bytes) -> tuple[bytes, dict[str, int]]:
        seen.append(len(data))
        if len(seen) == 2:
            raise ValueError("a file it cannot read")
        return data + b"    ", {"painted": 3, "dropped": 1}

    monkeypatch.setattr(paint_gaps, "paint", paint)
    ctx = context(tmp_path)
    (tmp_path / "work").mkdir()
    mesh_lods.build(ctx)
    textured = [argv for argv, _ in calls if argv[0] == "TextureMesh"]
    assert [argv[argv.index("--empty-color") + 1] for argv in textured] == ["8421504"] * 2
    out = ctx.output("real")
    levels = json.loads((out / "real.json").read_text())["lods"]
    # The recorded size is the painted file's; a level that cannot be painted still ships.
    assert [level["bytes"] for level in levels] == [seen[0] + 4, seen[1]]
    log = ctx.log_path.read_text()
    assert "lod0.glb: coloured 3 triangles no photo saw, dropped 1 loose ones" in log
    assert "lod1.glb: left the surfaces no photo saw grey" in log


def test_a_quick_build_makes_its_coarse_surface_itself(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import lidar_surface

    calls = fake_openmvs(monkeypatch, 200_000)
    run = StageContext.run

    def started(ctx: StageContext, argv: list[str]) -> None:
        if argv[0] == "InterfaceCOLMAP":
            (ctx.work_dir / "scene.mvs").write_text("scene")
        run(ctx, argv)

    monkeypatch.setattr(StageContext, "run", started)
    built: list[tuple[str, float]] = []

    def build(poses: Path, lidar: Path, target: Path, *, voxel: float, scale: float) -> Any:
        built.append((target.name, voxel))
        faces = 200_000 if target.name == "high.ply" else 50_000
        target.write_bytes(f"ply\nelement face {faces}\nend_header\n".encode())
        return {}

    monkeypatch.setattr(lidar_surface, "build", build)
    ctx = context(tmp_path, surface="lidar", coarse_triangles=50_000, refine=False)
    ctx = dataclasses.replace(ctx, _inputs={**ctx._inputs, "lidar.npz": tmp_path / "lidar.npz"})
    np.savez(tmp_path / "lidar.npz", a=np.zeros(1))
    ctx.work_dir.mkdir(parents=True, exist_ok=True)
    outcome = mesh_lods.build(ctx)
    # A quarter of the triangles: a grid twice as wide.
    assert built == [("high.ply", 0.02), ("coarse.ply", 0.04)]
    textures = [argv for argv, _ in calls if argv[0] == "TextureMesh"]
    assert [t[t.index("-m") + 1] for t in textures] == ["high.ply", "coarse.ply"]
    # OpenMVS's own reduction aborts on this kind of surface.
    assert not any("--decimate" in t for t in textures)
    assert outcome.metrics["lods"] == 2


@pytest.mark.parametrize(
    ("change", "said"),
    [
        ({"enabled": False}, "off"),
        ({"no lidar": True}, "no LiDAR"),
        ({}, "ValueError: no surface was seen"),
    ],
)
def test_a_quick_build_that_cannot_be_made_leaves_no_levels_and_no_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: dict[str, Any], said: str
) -> None:
    ctx = context(tmp_path, surface="lidar", **change)
    ctx = dataclasses.replace(ctx, _produces={"quick": ArtifactDecl("quick", kind="dir")})
    if "no lidar" not in change:
        ctx = dataclasses.replace(ctx, _inputs={**ctx._inputs, "lidar.npz": tmp_path / "l.npz"})
        (tmp_path / "l.npz").write_bytes(b"")
    (tmp_path / "poses").mkdir()
    (tmp_path / "poses/images.bin").write_bytes(struct.pack("<Q", 0))

    def fails(ctx: StageContext, target: str) -> None:
        (ctx.output(target) / "lod0.glb").write_bytes(b"half")
        raise ValueError("no surface was seen")

    monkeypatch.setattr(mesh_lods, "build", fails)
    outcome = mesh_lods.quick(ctx)
    assert outcome.metrics == {"lods": 0, "skipped": said}
    out = ctx.output("quick")
    assert [p.name for p in out.iterdir()] == ["real.json"]
    assert json.loads((out / "real.json").read_text())["lods"] == []


def test_a_switched_off_stage_needs_no_machine() -> None:
    from runners import RunnerSet, StubRunner

    remote = StubRunner()
    recipe = load_recipe("photo-mesh")
    runners = RunnerSet.cloud(remote)
    on = {s.id: s for s in plan_recipe(recipe).stages}["quick"]
    off = {s.id: s for s in plan_recipe(recipe.with_params({"quick": {"enabled": False}})).stages}
    assert runners.for_stage(on) is remote
    assert runners.for_stage(off["quick"]) is runners.cpu


def _blocks_build(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, **params: Any) -> Any:
    fake_openmvs(monkeypatch, faces=2_000_000)
    ctx = context(tmp_path, **params)
    (tmp_path / "work").mkdir()
    outcome = mesh_lods.build(ctx)
    out = ctx.output("real")
    return out, json.loads((out / "real.json").read_text()), outcome.metrics, ctx


def test_detail_blocks_stay_off_until_asked_for(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(detail_blocks, "cut", lambda *_: pytest.fail("cut without being asked"))
    out, document, metrics, _ = _blocks_build(tmp_path, monkeypatch)
    assert "blocks" not in document and "blocks" not in metrics
    assert not (out / "model.blocks").exists()


def test_detail_blocks_are_one_file_named_in_the_document(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    room, cut = build_room(density=1, step=0.2, page=512), detail_blocks.cut
    monkeypatch.setattr(detail_blocks, "_gltfpack", lambda raw, settings, flags: raw)
    asked = []

    def small(_: bytes, folder: Path, settings: detail_blocks.Settings) -> dict[str, Any]:
        asked.append(settings.workers)
        return cut(room, folder, detail_blocks.Settings(512))

    monkeypatch.setattr(detail_blocks, "cut", small)
    out, document, metrics, _ = _blocks_build(tmp_path, monkeypatch, detail_blocks=True, threads=3)
    assert asked == [3]
    blocks = document["blocks"]
    assert (out / blocks["file"]).read_bytes()[:4] == b"TVBK"
    assert blocks["file"].endswith(".blocks")
    assert blocks["bounds"] == document["lods"][1]["bounds"]
    assert blocks["triangles"] == len(detail_blocks.read(room).faces)
    assert blocks["count"] == metrics["blocks"] > 1
    assert [level["lod"] for level in document["lods"]] == [0, 1]


def test_blocks_that_cannot_be_cut_leave_the_finished_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fails(*_: Any) -> None:
        raise RuntimeError("gltfpack failed")

    monkeypatch.setattr(detail_blocks, "cut", fails)
    out, document, _, ctx = _blocks_build(tmp_path, monkeypatch, detail_blocks=True)
    assert "blocks" not in document and len(document["lods"]) == 2
    assert not (out / "model.blocks").exists()
    assert "no detail blocks" in ctx.log_path.read_text()
