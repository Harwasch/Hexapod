import json
import subprocess
from pathlib import Path
from time import perf_counter

import mujoco as mj
import numpy as np
import pytest
import trimesh

from room_bench import _repair, _shapes, scene, solid
from room_bench.model import GlbEditor, Model, Row, load_glb, move_node
from room_bench.solid import LIMITS as L
from room_bench.solid import check

Mesh = trimesh.Trimesh
MM_EPS = 1000 * 10 ** (-L.precision)


def box(
    x: float = 0, y: float = 0, z: float = 0, size: tuple[float, float, float] = (0.2, 0.2, 0.2)
) -> Mesh:
    mesh: Mesh = trimesh.creation.box(extents=size)
    mesh.apply_translation([x, y + size[1] / 2, z])
    return mesh


def shell() -> Mesh:
    return Mesh(
        [[-2, 0, -2], [-2, 0, 2], [2, 0, 2], [2, 0, -2], [-2, 3, -2], [-2, 3, 2]],
        [[0, 1, 2], [2, 3, 0], [1, 0, 4], [4, 5, 1]],
        process=False,
    )


def draft(
    *,
    fixed: tuple[str, ...] = (),
    reasons: dict[str, str] | None = None,
    removed: dict[str, str] | None = None,
    **meshes: Mesh,
) -> bytes:
    rows: list[Row] = []
    meshes = {"shell": shell(), **meshes}
    for name in meshes:
        movable = name != "shell" and name not in fixed
        extra: Row = {
            "name": name,
            "class": name,
            "movable": movable,
            "massKg": 2 if movable else 0,
            "material": "wood",
        }
        if reasons and name in reasons:
            extra["fixedReason"] = reasons[name]
        if name == "shell" and removed:
            extra["removed"] = removed
        rows.append(extra)
    return Model(meshes, rows).encode(draft=True)


@pytest.mark.parametrize("where", ["floor", "wall", "pair"])
@pytest.mark.parametrize("depth", [L.overlap / 2, L.overlap * 2])
def test_overlap(tmp_path: Path, where: str, depth: float) -> None:
    if where == "pair":
        data = draft(low=box(), high=box(y=0.2 - depth))
    elif where == "floor":
        data = draft(high=box(y=-depth))
    else:
        data = draft(high=box(x=-1.9 - depth))
    result = check(data, tmp_path)
    if depth < L.overlap:
        assert result.passed, result.problems
    else:
        p = result.problems[0]
        assert p["kind"] == "overlap", result.problems
        assert "high" in p["objects"]
        assert p["mm"] == pytest.approx(depth * 1000, abs=MM_EPS)
        assert ("+X" if where == "wall" else "+Y") in p["direction"]
        assert result.gravity == "skipped"


def join(*parts: Mesh) -> Mesh:
    combined = trimesh.util.concatenate(list(parts))
    assert isinstance(combined, Mesh)
    return combined


def table(y: float = 0) -> Mesh:
    return join(
        box(y=y + 0.6, size=(1.2, 0.06, 1)),
        *(box(x, y, z, (0.06, 0.6, 0.06)) for x in (-0.5, 0.5) for z in (-0.4, 0.4)),
    )


def test_clearances(tmp_path: Path) -> None:
    tray = join(
        box(y=0, size=(0.6, 0.04, 0.6)),
        *(box(x, 0.04, 0, (0.04, 0.3, 0.6)) for x in (-0.28, 0.28)),
        *(box(0, 0.04, z, (0.52, 0.3, 0.04)) for z in (-0.28, 0.28)),
    )
    chair = join(
        box(0, 0.3, 0.36, (0.4, 0.05, 0.4)),
        box(0, 0.35, 0.54, (0.4, 0.4, 0.04)),
        *(box(x, 0, z, (0.06, 0.3, 0.06)) for x in (-0.16, 0.16) for z in (0.2, 0.52)),
    )
    for data in (
        draft(lower=box(), middle=box(y=0.2), upper=box(y=0.4)),
        draft(tray=tray, inside=box(y=0.04)),
        draft(table=table(), chair=chair),
        draft(
            fixed=("picture",),
            reasons={"picture": "hangs on a hook"},
            picture=box(-1.98, 1, 0, (0.04, 0.3, 0.3)),
        ),
        draft(table=table(0.012), rug=box(size=(1.6, 0.012, 1.6))),
    ):
        result = check(data, tmp_path)
        assert result.passed, result.problems
        model = load_glb(result.data, final=True)
        assert all(r["collision"] != "static" for r in model.rows if r["name"] != "shell")


@pytest.mark.parametrize("depth", [0.16, 0.35])
def test_through(tmp_path: Path, depth: float) -> None:
    data = draft(below=box(y=-depth), wall=box(-2.06, 0.4))
    result = check(data, tmp_path)
    entries = {p["move"]: p for p in result.problems if p["kind"] == "overlap"}
    assert entries["below"]["vectorMm"] == pytest.approx([0, depth * 1000, 0], abs=MM_EPS)
    assert entries["wall"]["vectorMm"] == pytest.approx([160, 0, 0], abs=MM_EPS)


def test_reasons(tmp_path: Path) -> None:
    result = check(
        draft(fixed=("book", "art"), book=box(), art=box(-1.9, 1)), tmp_path, history={"old", "art"}
    )
    assert {(p["kind"], p["objects"][0]) for p in result.problems} == {
        ("missing", "old"),
        ("fixed", "book"),
        ("fixed", "art"),
    }
    data = draft(
        fixed=("book",),
        book=box(),
        updated=box(1),
        removed={"old": "renamed to updated"},
        reasons={"book": "attached"},
    )
    result = check(data, tmp_path, history={"book", "old"})
    assert result.passed
    assert result.fixedReasons == {"book": "attached"} and result.removed == {
        "old": "renamed to updated"
    }
    assert result.counts == {"objects": 2, "fixed": 1, "movable": 1}
    bad = check(
        draft(reasons={"book": " "}, book=box(), removed={"old": "x" * (L.reasons + 1)}), tmp_path
    )
    assert len(bad.problems) == 2 and all(p["kind"] == "reason" for p in bad.problems)


def soup() -> Mesh:
    n = 4 * L.pieces
    return Mesh(
        np.random.default_rng(0).random((3 * n, 3)), np.arange(3 * n).reshape(-1, 3), process=False
    )


def test_bad_solids(tmp_path: Path) -> None:
    zero = box()
    zero.vertices[:, :2] = 0
    data = draft(scraps=soup(), zero=zero)
    result = check(data, tmp_path)
    assert result.gravity == "skipped"
    assert result.problems == check(data, tmp_path).problems
    by_name = {p["objects"][0]: p["text"] for p in result.problems}
    assert by_name["scraps"].startswith("scraps can't be turned into a solid: ")
    assert str(L.pieces) in by_name["scraps"] and "split" in by_name["scraps"]
    assert "zero area" in by_name["zero"]
    edit = GlbEditor(draft(broken=box()))
    node = next(n for n in edit.doc["nodes"] if n.get("name") == "broken")
    pos = edit.doc["meshes"][node["mesh"]]["primitives"][0]["attributes"]["POSITION"]
    start = edit.doc["bufferViews"][edit.doc["accessors"][pos]["bufferView"]].get("byteOffset", 0)
    edit.binary[start : start + 4] = np.float32(np.inf).tobytes()
    assert "1 non-finite" in check(edit.encode(), tmp_path).summary()


def test_seams_and_winding(tmp_path: Path) -> None:
    mesh = box()
    mesh.unmerge_vertices()
    mesh.faces[0] = mesh.faces[0, ::-1]
    mesh = Mesh(
        mesh.vertices,
        mesh.faces,
        vertex_normals=np.repeat(mesh.face_normals, 3, axis=0),
        process=False,
    )
    painted(mesh)
    assert isinstance(mesh.visual, trimesh.visual.texture.TextureVisuals)
    mesh.visual.uv[:] = np.tile([[0, 0], [1, 0], [0, 1]], (len(mesh.faces), 1))
    data = draft(item=mesh)
    result = check(data, tmp_path)
    assert result.passed, result.problems
    before, after = GlbEditor(data), GlbEditor(result.data)
    assert after.binary.startswith(before.binary)
    for key in ("meshes", "bufferViews", "accessors", "materials", "textures", "images"):
        assert before.doc[key] == after.doc[key][: len(before.doc[key])]
    model = load_glb(result.data, final=True)
    (child,) = model.rows[1]["collision"]
    assert len(model.meshes[child].vertices) == 8
    assert model.meshes[child].volume == pytest.approx(box().volume)
    assert check(result.data, tmp_path, embedded=True).passed


def test_metric_seams(tmp_path: Path) -> None:
    left = box(x=-0.1)
    left.update_faces(left.face_normals[:, 1] > 0)
    # Reuse the cache across a sub-micron change in the seam width.
    for microns, count in [(0.9, 1), (1.1, 2)]:
        right = left.copy().apply_translation([0.2 + microns * 1e-6 / 2, 0, 0])
        parts, _ = _shapes.build(join(left, right), tmp_path, np.diag([2.0, 1.0, 1.0]), L)
        assert len(parts) == count and all(p.is_volume for p in parts)


def test_small_side_hole(tmp_path: Path) -> None:
    mesh = box(size=(0.2, 0.008, 0.008))
    mesh.update_faces(mesh.face_normals[:, 0] >= 0)
    mesh.faces = np.vstack([mesh.faces, mesh.faces[0, ::-1]])
    result = check(draft(bar=mesh), tmp_path)
    assert result.passed, result.problems
    model = load_glb(result.data, final=True)
    (child,) = model.rows[1]["collision"]
    assert model.meshes[child].volume == pytest.approx(0.2 * 0.008**2)


def test_missing_bottom(tmp_path: Path) -> None:
    mesh = box()
    mesh.update_faces(mesh.face_normals[:, 1] >= 0)
    data = draft(bin=mesh)
    turn = np.eye(4)
    turn[:2, :2] = [[0, -1], [1, 0]]
    sideways = draft(bin=mesh.copy().apply_transform(turn.T))
    for source in (data, move_node(sideways, "bin", turn)):
        result = check(source, tmp_path)
        assert result.passed, result.problems
        assert len(load_glb(result.data, final=True).rows[1]["collision"]) == 1
        assert check(result.data, tmp_path, embedded=True).passed
    poke = check(draft(bin=mesh, block=box(x=0.198)), tmp_path)
    assert poke.problems[0]["kind"] == "overlap"
    assert poke.problems[0]["mm"] == pytest.approx(2, abs=MM_EPS)
    assert check(poke.data, tmp_path, embedded=True).problems == poke.problems
    turn = np.diag([1.0, -1.0, -1.0, 1.0])
    turn[1, 3] = 0.2
    inside = draft(bin=mesh, block=box(size=(0.1, 0.1, 0.1)))
    result = check(move_node(inside, "bin", turn), tmp_path)
    assert result.passed, result.problems
    assert check(result.data, tmp_path, embedded=True).passed


def test_sheets(tmp_path: Path) -> None:
    rug = box(y=-0.2)
    rug.update_faces(rug.face_normals[:, 1] > 0)
    picture = box(-2.1, 1)
    picture.update_faces(picture.face_normals[:, 0] > 0)
    data = draft(fixed=("art",), reasons={"art": "hung"}, art=picture, rug=rug)
    result = check(move_node(data, "rug", np.diag([-2.0, 3.0, 1.0, 1.0])), tmp_path)
    assert result.passed, result.problems
    model = load_glb(result.data, final=True)
    for row, axis, sign in zip(model.rows[1:], (0, 1), (-1, 1), strict=True):
        (child,) = row["collision"]
        assert model.meshes[child].bounds[:, axis] == pytest.approx(
            (model.meshes[row["name"]].bounds[0, axis] + np.sort([sign * L.sheet, 0])).astype("f4"),
            abs=L.radius,
        )
    assert check(result.data, tmp_path, embedded=True).passed
    rug.apply_translation([0, -0.002, 0])
    assert check(draft(rug=rug), tmp_path).problems[0]["kind"] == "overlap"


@pytest.mark.parametrize("reverse", [False, True])
def test_rug_on_slab(tmp_path: Path, reverse: bool) -> None:
    floor = box(y=-0.1, size=(4, 0.1, 4))
    rug = box(y=-0.2)
    rug.update_faces(rug.face_normals[:, 1] > 0)
    if reverse:
        rug.invert()
    result = check(draft(shell=floor, rug=rug), tmp_path)
    assert result.passed and result.gravity == "passed", result.problems

    # Replay just the saved geometry in MuJoCo, independent of the gate.
    saved = load_glb(result.data, final=True)
    (child,) = saved.rows[1]["collision"]
    part = saved.meshes[child]
    assert part.is_volume and part.bounds[:, 1] == pytest.approx([0, L.sheet])
    spec = mj.MjSpec()
    spec.add_mesh(name="rug", uservert=scene.from_y_up(part.vertices).ravel())
    body = spec.worldbody.add_body()
    body.add_freejoint()
    body.add_geom(type=mj.mjtGeom.mjGEOM_MESH, meshname="rug", mass=saved.rows[1]["massKg"])
    rectangles, remainder = solid._rectangles(saved.meshes["shell"])
    assert remainder is None
    for rect in rectangles:
        low, high = scene.from_y_up(rect)
        spec.worldbody.add_geom(
            type=mj.mjtGeom.mjGEOM_BOX,
            pos=(low + high) / 2,
            size=np.maximum(abs(high - low) / 2, L.radius),
            solref=L.solref,
        )
    model = spec.compile()
    state = mj.MjData(model)
    mj.mj_step(model, state, nstep=L.steps)
    assert np.linalg.norm(state.qpos[:3]) <= L.drift

    rug.apply_translation([0, -0.002, 0])
    bad = check(draft(shell=floor, rug=rug), tmp_path)
    assert bad.problems[0]["kind"] == "overlap"


def test_sheet_angle() -> None:
    # World up is local +X. Scaling changes the angle of the normal to up.
    mesh = Mesh([[0, 0, 0], [0, 0, 1], [1, -1, 0]], [[0, 1, 2]], process=False)
    for height, upward in [(0.5, False), (1.0, True), (2.0, True)]:
        (part,) = _repair.validate(mesh, L, np.diag([1.0, height, 1.0]), np.array([-1.0, 0, 0]))
        assert part.is_volume and (part.bounds[1, 0] > 1) == upward


@pytest.mark.parametrize("reverse", [False, True])
def test_open_bin(reverse: bool) -> None:
    mesh = box()
    mesh.update_faces(mesh.face_normals[:, 1] <= 0)
    if reverse:
        mesh.invert()
    parts = _repair.validate(mesh, L)
    assert len(parts) == 5
    bottom = min(parts, key=lambda p: p.extents[1])
    assert bottom.bounds[:, 1] == pytest.approx([0, L.sheet])


def test_junction(tmp_path: Path) -> None:
    mesh = Mesh(
        [[0, 0, 0], [0, 0, 1], [1, 0, 0], [-1, 0, 0], [0, 1, 0]],
        [[0, 1, 2], [1, 0, 3], [0, 1, 4]],
        process=False,
    )
    result = check(draft(fixed=("tee",), reasons={"tee": "bolted"}, tee=mesh), tmp_path)
    assert result.passed, result.problems
    assert check(result.data, tmp_path, embedded=True).passed


def test_curtain(tmp_path: Path) -> None:
    from time_solid import grid

    mesh = grid(160, 64)
    x, _, y = mesh.vertices.T
    mesh.vertices = np.column_stack((x / 12, 1.5 + y / 9, 0.04 * np.sin(2 * x)))
    result = check(draft(fixed=("cloth",), reasons={"cloth": "hung"}, cloth=mesh), tmp_path)
    assert result.passed, result.problems
    assert result.timings["shapes"] < L.seconds_per_object
    assert 1 < len(load_glb(result.data, final=True).rows[1]["collision"]) <= L.pieces
    assert check(result.data, tmp_path, embedded=True).passed


def test_coarse_curtain(tmp_path: Path) -> None:
    from time_solid import grid

    mesh = grid(120, 1)
    x, _, y = mesh.vertices.T
    x = (x + 12) / 16
    mesh.vertices = np.column_stack((x, 1.5 + y * 1.1 / 9, 0.04 * np.sin(2 * np.pi * x / 0.25)))
    start = perf_counter()
    pieces, (gap, _, _) = _shapes.build(mesh, tmp_path, np.eye(3), L)
    assert perf_counter() - start < 8
    assert 1 < len(pieces) <= L.pieces and gap <= L.shape_gap


def test_support_and_gravity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    gap = L.reach / 2
    result = check(draft(base=box(), loose=box(y=0.2 + gap)), tmp_path)
    p = result.problems[0]
    assert p["objects"] == ["loose", "base"] and p["mm"] == pytest.approx(gap * 1000, abs=MM_EPS)
    assert result.gravity == "skipped"
    data = draft(fixed=("base",), reasons={"base": "bolted"}, base=box(), loose=box(0.16, 0.2))
    result = check(data, tmp_path)
    p = result.problems[0]
    assert p["kind"] == "moved" and p["objects"] == ["loose"] and p["neighbours"] == ["base"]
    assert "-Y" in p["direction"] and p["mm"] > L.drift * 1000 and p["degrees"] > L.angle

    def warning(m: mj.MjModel, d: mj.MjData) -> None:
        d.warning[0].number = 1

    monkeypatch.setattr(mj, "mj_step", warning)
    bad = check(data, tmp_path)
    assert bad.problems[0]["kind"] == "unstable" and "loose" in bad.summary()


def painted(mesh: Mesh, color: int = 0) -> Mesh:
    from PIL import Image
    from trimesh.visual.texture import TextureVisuals

    mesh.visual = TextureVisuals(
        uv=np.zeros((len(mesh.vertices), 2)), image=Image.new("RGB", (4, 4), (color, 60, 30))
    )  # type: ignore[no-untyped-call]
    return mesh


@pytest.mark.parametrize("gap", [L.reach / 2, -L.reach / 2, L.reach * 1.5, -L.reach * 1.5])
def test_settle(tmp_path: Path, gap: float) -> None:
    data = draft(item=painted(box(y=gap)))
    result = check(data, tmp_path, settle=True)
    expected = abs(gap) <= L.reach
    assert result.passed == expected, result.problems
    if expected:
        assert result.moves["item"]["vectorMm"] == pytest.approx([0, -gap * 1000, 0], abs=MM_EPS)
    else:
        assert not result.moves and "unchanged" in result.summary()
    before = load_glb(data, require_metadata=True)
    after = load_glb(result.data, final=True)
    assert np.array_equal(before.geometry()[1].texture, after.geometry()[1].texture)
    assert after.meshes["item"].bounds[0, 1] == pytest.approx(0 if expected else gap, abs=1e-6)


@pytest.mark.parametrize("offset", [L.overlap, L.overlap * 1.1])
def test_replay(tmp_path: Path, offset: float) -> None:
    data = draft(bottom=box(), top=box(y=0.2 - offset))
    result = check(data, tmp_path)
    assert result.passed == (offset <= L.overlap), result.problems
    path = tmp_path / "out.glb"
    path.write_bytes(result.data)
    for other in [
        check(path.read_bytes(), tmp_path, embedded=True),
        check(data, tmp_path),
        check(result.data, tmp_path),
    ]:
        assert result.problems == other.problems and result.passed == other.passed
    json.dumps(result.problems, allow_nan=False)


def elbow() -> Mesh:
    xy = np.array([[0.0, 0.0], [0.3, 0.0], [0.3, 0.1], [0.1, 0.1], [0.1, 0.3], [0.0, 0.3]])
    faces = np.array([[0, 1, 3], [1, 2, 3], [0, 3, 5], [3, 4, 5]])
    return trimesh.creation.extrude_triangulation(xy, faces, 0.2)


def test_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data = draft(piece=painted(elbow()))
    result = check(data, tmp_path)
    assert result.passed, result.problems
    assert check(result.data, tmp_path, embedded=True).passed
    shift = np.eye(4)
    shift[0, 3] = 0.3
    variants = (data, move_node(data, "piece", shift), draft(renamed=painted(elbow(), 40)))
    with monkeypatch.context() as patch:

        def unexpected(*args: object, **kwargs: object) -> None:
            pytest.fail("unexpected decomposition")

        patch.setattr(subprocess, "run", unexpected)
        for source in variants:
            assert check(source, tmp_path).passed
    (path,) = tmp_path.iterdir()
    path.write_bytes(b"corrupt")
    assert check(data, tmp_path).passed and path.stat().st_size > len(b"corrupt")


def test_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from dataclasses import replace

    monkeypatch.setattr(solid, "LIMITS", replace(L, seconds_per_object=L.timestep))
    result = check(draft(elbow=elbow(), other=box(-1)), tmp_path)
    assert (
        result.problems[0]["kind"] == "solid"
        and "elbow can't be turned into a solid: exceeded" in result.summary()
    )


@pytest.mark.parametrize("delta", [-(L.shape_gap + L.overlap), L.shape_gap + L.overlap])
def test_fit(tmp_path: Path, delta: float) -> None:
    data = check(draft(stool=table()), tmp_path).data
    child = load_glb(data, final=True).rows[1]["collision"][1]
    transform = np.eye(4)
    transform[1, 3] = delta
    bad = move_node(data, child, transform)
    result = check(bad, tmp_path, embedded=True)
    p = next(p for p in result.problems if p["kind"] == "fit")
    assert p["objects"] == ["stool"] and p["side"] == "underside"
    assert p["mm"] == pytest.approx(abs(delta) * 1000, abs=MM_EPS)
    assert p["error"] == ("missing" if delta > 0 else "excess")
    assert check(bad, tmp_path).passed


def test_fixed_and_many(tmp_path: Path) -> None:
    result = check(
        draft(fixed=("a", "b"), a=box(), b=box(0.17)),
        tmp_path,
        history={str(i) for i in range(L.reports)},
    )
    assert result.omitted == 3 and len(result.problems) == L.reports
    assert result.problems[0]["objects"] == ["a", "b"]
    assert result.problems[0]["vectorMm"] == pytest.approx([30, 0, 0], abs=MM_EPS)


@pytest.mark.parametrize("depth", [0, L.overlap / 2, L.overlap * 2, 0.16, 0.4])
def test_floor_slab(tmp_path: Path, depth: float) -> None:
    data = draft(shell=box(y=-0.1, size=(4, 0.1, 4)), item=box(y=-depth))
    result = check(data, tmp_path)
    if depth <= L.overlap:
        assert result.passed, result.problems
    else:
        assert result.problems[0]["vectorMm"] == pytest.approx([0, depth * 1000, 0], abs=MM_EPS)


def test_corner(tmp_path: Path) -> None:
    gap = L.reach / 2
    result = check(draft(item=box(-1.9 - gap, -gap)), tmp_path)
    assert result.problems[0]["vectorMm"] == pytest.approx([gap * 1000, gap * 1000, 0], abs=MM_EPS)


def test_end_pose(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def transient(m: mj.MjModel, d: mj.MjData) -> None:
        d.time += m.opt.timestep
        d.qpos[0] = 0 if d.time > m.opt.timestep else L.reach

    monkeypatch.setattr(mj, "mj_step", transient)
    assert check(draft(item=box()), tmp_path).passed


def test_splitter_foot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Even a completed decomposition must pass the independent fit test."""
    import sys

    bulge = L.shape_gap + L.overlap

    def wrong(*args: object, **kwargs: object) -> list[Mesh]:
        return [
            box(0.15, -bulge, 0.1, (0.3, 0.1 + bulge, 0.2)),
            box(0.05, 0.1, 0.1, (0.1, 0.2, 0.2)),
        ]

    def inline(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        monkeypatch.setattr(sys, "argv", command[2:])
        _shapes.decompose()
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(_shapes, "_split", wrong)
    monkeypatch.setattr(subprocess, "run", inline)
    result = check(draft(foot=elbow()), tmp_path)
    problem = next(p for p in result.problems if p["kind"] == "fit")
    assert problem["objects"] == ["foot"] and problem["side"] == "underside"
    assert problem["mm"] == pytest.approx(bulge * 1000, abs=MM_EPS)
    assert check(result.data, tmp_path, embedded=True).problems == result.problems


def test_crash(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def crashed(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(command, -9)

    monkeypatch.setattr(subprocess, "run", crashed)
    result = check(draft(curved=elbow(), other=box(-1, L.reach)), tmp_path)
    assert "curved" in result.summary() and "exit -9" in result.summary()
    assert any(p["kind"] == "floating" and "other" in p["objects"] for p in result.problems)


def test_volume_and_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    step = mj.mj_step
    calls = 0

    def inspect(m: mj.MjModel, d: mj.MjData) -> None:
        nonlocal calls
        if not calls:
            assert m.opt.integrator == mj.mjtIntegrator.mjINT_EULER
            assert m.opt.timestep == L.timestep and m.opt.cone == L.cone
            assert m.opt.gravity[2] == -L.gravity
            assert np.allclose(m.geom_friction, L.friction) and np.allclose(m.geom_solref, L.solref)
            assert d.xipos[1, 0] == pytest.approx(0.4 / 9, abs=1e-6)
            assert m.body_mass[1] == pytest.approx(2)
        calls += 1
        step(m, d)

    monkeypatch.setattr(mj, "mj_step", inspect)
    data = draft(
        pair=join(box(), box(0.4, size=(0.1, 0.1, 0.1))),
        fixed=("art",),
        art=box(-1.9, 1),
        reasons={"art": "screwed on"},
    )
    assert check(data, tmp_path).passed
    assert calls == L.steps


def test_only_move_free_body(tmp_path: Path) -> None:
    data = draft(
        item=box(y=0.2 - L.reach / 2), fixed=("stand",), stand=box(), reasons={"stand": "anchored"}
    )
    result = check(data, tmp_path)
    assert result.problems[0]["move"] == "item" and "+Y" in result.problems[0]["direction"]
    after = check(data, tmp_path, settle=True)
    assert after.passed and set(after.moves) == {"item"}
    assert after.moves["item"]["mm"] == pytest.approx(L.reach * 500, abs=MM_EPS)
    for n in ("stand", "shell"):
        assert np.array_equal(
            load_glb(data).meshes[n].vertices, load_glb(after.data).meshes[n].vertices
        )


def test_nonfinite_bounds(tmp_path: Path) -> None:
    bad = box()
    bad.vertices[0, 0] = np.nan
    result = check(draft(bad=bad, high=box(1, L.reach)), tmp_path)
    assert result.problems[0]["objects"] == ["bad"] and "non-finite" in result.summary()
    assert result.problems[1]["objects"] == ["high", "shell"]
    json.dumps(result.problems, allow_nan=False)


def test_shell_sides(tmp_path: Path) -> None:
    board = box(0, 2.4, 0, (1, 0.03, 0.4))
    pillar = box(0.9, 0, 0, (0.2, 3, 0.4))
    for sheet in (False, True):
        if sheet:
            board.update_faces(board.face_normals[:, 1] > 0)
            pillar.update_faces(pillar.face_normals[:, 0] > 0)
            board.invert()
        walls = join(shell(), board, pillar)
        assert check(draft(shell=walls, cup=box(y=2.43), book=box(1.1)), tmp_path).passed
        data = draft(
            shell=walls, cup=box(y=2.428), lamp=box(-0.3, 2.202 + 0.03 * sheet), book=box(1.098)
        )
        moves = {
            p["move"]: p["vectorMm"]
            for p in check(data, tmp_path).problems
            if p["kind"] == "overlap"
        }
        for name, delta in (("cup", [0, 2, 0]), ("lamp", [0, -2, 0]), ("book", [2, 0, 0])):
            assert moves[name] == pytest.approx(delta, abs=MM_EPS)


def test_partial_settle(tmp_path: Path) -> None:
    data = draft(
        top=box(y=0.415),
        middle=box(y=0.21),
        bottom=box(y=0.005),
        ok=box(1, -0.01),
        bad=box(-1, 0.1),
    )
    result = check(data, tmp_path, settle=True)
    assert set(result.moves) == {"top", "middle", "bottom", "ok"}
    assert result.moves["top"]["mm"] == pytest.approx(15, abs=MM_EPS)
    assert (
        len(result.problems) == 1 and "bad" in result.summary() and "unchanged" in result.summary()
    )


def test_collision_cleanup(tmp_path: Path) -> None:
    mesh = box()
    mesh.invert()
    vertices = np.vstack([mesh.vertices, mesh.vertices[0]])
    faces = np.vstack([mesh.faces, [0, 8, 2]])
    faces[0, faces[0] == 0] = 8
    data = draft(item=Mesh(vertices, faces, process=False))
    result = check(data, tmp_path)
    assert result.passed, result.problems
    assert len(load_glb(result.data, final=True).meshes["item"].faces) == len(faces)


def test_ambiguous_pair(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def ambiguous(*args: object) -> float:
        return -0.15

    monkeypatch.setattr(mj, "mj_geomDistance", ambiguous)
    r = check(draft(a=box(), b=box(0, 0.05, 0, (0.1, 0.1, 0.1)), high=box(1, 0.1)), tmp_path)
    assert [p["kind"] for p in r.problems] == ["overlap", "floating"]
    assert r.problems[0]["mm"] == pytest.approx(150)


def test_moved_vertices(tmp_path: Path) -> None:
    for dx in (0, 0.313):
        m = elbow().apply_translation([dx, 0, dx])
        result = check(draft(p=m), tmp_path)
        assert result.passed and check(result.data, tmp_path, embedded=True).passed
    assert len(list(tmp_path.iterdir())) == 1


def test_timeout_checkpoint_and_cached_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    attempts = []

    def interrupted(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        path = Path(command[3])
        attempts.append(path)
        if len(attempts) == 1:
            path.with_suffix(".out").write_bytes(_shapes.pack([elbow().convex_hull]))
        raise subprocess.TimeoutExpired(command, L.seconds_per_object)

    def unexpected(*args: object) -> None:
        pytest.fail("parent retried an unbounded fit after timeout")

    monkeypatch.setattr(_shapes, "measured", unexpected)
    monkeypatch.setattr(subprocess, "run", interrupted)
    for _ in range(2):
        result = check(draft(a=elbow()), tmp_path)
        assert "exceeded" in result.summary()
        other = elbow()
        other.apply_scale(2)  # type: ignore[no-untyped-call]
        assert "exceeded" in check(draft(b=other), tmp_path).summary()
    assert len(attempts) == 2


def test_curved_solids(tmp_path: Path) -> None:
    from time_solid import curved

    data = draft(
        vase=curved("vase", sections=48), sofa=curved("sofa").apply_translation([0, 0.4, 0])
    )
    result = check(data, tmp_path)
    assert [p["kind"] for p in result.problems] == ["floating"], result.problems
    model = load_glb(result.data, final=True)
    assert all(1 < len(r["collision"]) <= L.pieces for r in model.rows if r["name"] != "shell")
    assert check(result.data, tmp_path, embedded=True).problems == result.problems


def test_dense_floor(tmp_path: Path) -> None:
    from time_solid import grid

    floor = grid(120, 90)
    floor.vertices[:, 1] = 0.0001 * np.sin(floor.vertices[:, 0])
    rug = box(y=-0.003, size=(2, 0.012, 3))
    result = check(draft(shell=floor, rug=rug), tmp_path)
    assert result.problems[0]["kind"] == "overlap" and "+Y" in result.problems[0]["direction"]
    # The interval batch must give the same answer as the convex query.
    from scipy.spatial import ConvexHull

    tris = floor.triangles[::137]
    off, down, up = solid._box_intervals(tris, *rug.bounds)
    for i, tri in enumerate(tris):
        eq = ConvexHull((tri[:, None] - rug.vertices).reshape(-1, 3)).equations
        assert off[i] == pytest.approx(eq[:, 3].max(), abs=L.radius)
        if np.isfinite(down[i]):
            for sign, value in ((-1, down[i]), (1, up[i])):
                planes = eq[eq[:, 1] * sign > 1e-10]
                assert value == pytest.approx(
                    sign * np.min(-planes[:, 3] / abs(planes[:, 1])), abs=L.radius
                )


def test_many_partial_fixes(tmp_path: Path) -> None:
    meshes: Row = {
        f"b{i}": box(
            (i % 10 - 4.5) * 0.35, 0.01 if i < 20 else 0.1 if i < 23 else 0, (i // 10 - 2.5) * 0.35
        )
        for i in range(60)
    }
    result = check(draft(**meshes), tmp_path, settle=True)
    assert set(result.moves) == {f"b{i}" for i in range(20)}
    assert len(result.problems) == 3


def test_isolate_broken_geometry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    build = _shapes.build

    def fail(mesh: Mesh, *args: object, **kwargs: object) -> tuple[list[Mesh], _shapes.Gap]:
        if mesh.bounds[0, 0] > 0:
            raise ArithmeticError("invalid geometry")
        return build(mesh, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(_shapes, "build", fail)
    result = check(draft(broken=box(1), other=box(y=0.04)), tmp_path)
    assert [issue["objects"] for issue in result.problems] == [["broken"], ["other", "shell"]]


def test_lifting_stack(tmp_path: Path) -> None:
    result = check(draft(upper=box(y=0.188), bottom=box(y=-0.008)), tmp_path, settle=True)
    assert result.passed, result.problems
    assert result.moves["upper"]["mm"] == pytest.approx(12, abs=MM_EPS)


def test_dense_trial_reuse(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from time_solid import grid

    floor = grid(120, 110)
    floor.vertices[:, 1] = 0.0001 * np.sin(floor.vertices[:, 0])
    data = draft(shell=floor, a=box(), b=box(1))
    assert check(data, tmp_path).passed
    calls = 0
    step = mj.mj_step

    def count(m: mj.MjModel, d: mj.MjData) -> None:
        nonlocal calls
        calls += 1
        step(m, d)

    monkeypatch.setattr(mj, "mj_step", count)
    assert check(data, tmp_path).passed and not calls
    assert check(data, tmp_path, whole=True).passed and calls == L.steps
    calls = 0
    moved = draft(shell=floor, a=box(-0.5), b=box(1))
    assert check(moved, tmp_path).passed and calls == L.steps


def test_touching_and_overlapping_parts(tmp_path: Path) -> None:
    data = draft(unit=join(box(), box(0.15), box(0.35, 0.2, 0.2)))
    assert check(data, tmp_path).passed


def test_unsuccessful_move_does_not_veto_others(tmp_path: Path) -> None:
    # Raising the trapped object would force it into the board.
    walls = join(shell(), box(0, 0.195, 0, (0.4, 0.02, 0.4)))
    data = draft(shell=walls, trapped=box(y=-0.01), free=box(1, 0.012))
    result = check(data, tmp_path, settle=True)
    assert set(result.moves) == {"free"} and "trapped" in result.summary()
    model = load_glb(result.data, final=True)
    assert model.meshes["trapped"].bounds[0, 1] == pytest.approx(-0.01)


def test_piece_broad_phase(monkeypatch: pytest.MonkeyPatch) -> None:
    # Only one pair of children shares a footprint across 3,000 pieces.
    from unittest.mock import Mock

    solids = {str(i): [box(float(i))] * 50 for i in range(60)}
    solids["0"][0] = box(-1)
    solids["1"][0] = box(-1, 0.2)
    model = Mock(geom_bodyid=np.repeat(np.arange(60), 50))
    data = Mock(geom_xpos=np.zeros((3000, 3)))
    query = Mock(return_value=0.0)
    monkeypatch.setattr(mj, "mj_geomDistance", query)
    contacts = solid.Contacts()
    solid._pairs(contacts, model, data, solids)
    query.assert_called_once()
    assert contacts.below == {"1": (0.0, "0")}


def test_past_finite_outer_wall(tmp_path: Path) -> None:
    result = check(draft(through=box(-2.25, 1), beyond_edge=box(-2.25, 1, 3)), tmp_path)
    overlaps = [p for p in result.problems if p["kind"] == "overlap"]
    assert len(overlaps) == 1 and overlaps[0]["move"] == "through"
    assert overlaps[0]["vectorMm"] == pytest.approx([350, 0, 0], abs=MM_EPS)


def test_board_edge(tmp_path: Path) -> None:
    walls = join(shell(), box(y=1.9, size=(1, 0.03, 0.4)))
    result = check(draft(shell=walls, item=box(0.46, 1.93)), tmp_path)
    assert not any(p["kind"] == "overlap" for p in result.problems)


def tilted(degrees: float, mesh: Mesh) -> Mesh:
    mesh.apply_transform(trimesh.transformations.rotation_matrix(np.radians(degrees), [0, 0, 1]))  # type: ignore[no-untyped-call]
    mesh.apply_translation([0, -mesh.bounds[0, 1], 0])
    return mesh


def test_settle_turn(tmp_path: Path) -> None:
    pole = tilted(10, box(size=(0.05, 1, 0.05))).apply_translation([1, 0, 0])
    item = tilted(3, box())
    result = check(draft(item=item, pole=pole), tmp_path, settle=True)
    assert not result.passed and set(result.moves) == {"item"}, result.problems
    assert result.moves["item"]["degrees"] == pytest.approx(3, abs=L.angle)
    model = load_glb(result.data, final=True)
    assert np.allclose(model.meshes["pole"].vertices, pole.vertices)
    assert np.ptp(np.sort(model.meshes["item"].vertices[:, 1])[:4]) < L.overlap
    assert check(draft(item=item), tmp_path, settle=True).passed


def test_bumpy_blanket(tmp_path: Path) -> None:
    blanket = join(
        *(box(x, 0.001 * i**2, size=(0.12, 0.03, 0.45)) for i, x in enumerate((-0.12, 0, 0.12)))
    )
    result = check(draft(blanket=tilted(2, blanket)), tmp_path, settle=True)
    assert result.passed and result.moves["blanket"]["degrees"] > L.angle, result.problems


def test_fixed_needs_reason(tmp_path: Path) -> None:
    # Touching a wall or another fixed object is not a reason.
    for x in (0.0, -1.9, 0.7):
        data = draft(fixed=("item", "base"), item=box(x), base=box(0.9), reasons={"base": "bolted"})
        result = check(data, tmp_path)
        assert [(p["kind"], p["objects"]) for p in result.problems] == [("fixed", ["item"])]
        assert "extras.fixedReason" in result.summary()


def test_invalid_room_messages(tmp_path: Path) -> None:
    """The author learns what is wrong with their file, but no library internals."""
    edit = GlbEditor(draft(item=box()))
    item = next(n for n in edit.doc["nodes"] if n.get("name") == "item")
    del item["extras"]["massKg"]
    assert "invalid object metadata for item" in check(edit.encode(), tmp_path).summary()
    assert "truncated GLB" in check(b"", tmp_path).summary()
    assert "expected GLB 2" in check(b"x" * 40, tmp_path).summary()


def test_corner_floor(tmp_path: Path) -> None:
    """Things stay put on a few large triangles that don't form a rectangle."""
    floor = Mesh(
        [[-3, 0, -2.5], [-3, 0, 2.5], [2.2, 0, 2.5], [3, 0, 1.7], [3, 0, -2.5]],
        [[0, 1, 2], [0, 2, 3], [0, 3, 4]],
        process=False,
    )
    rug = box(y=-0.2, size=(0.8, 0.2, 0.6))
    rug.update_faces(rug.face_normals[:, 1] > 0)
    rng = np.random.default_rng(0)
    items = {
        f"item{i}": box(i % 6 - 2.4, 0, i // 6 - 1.9, (rng.uniform(0.05, 0.8), h, 0.6))
        for i, h in enumerate([0.002, 0.03, 0.3, 1] * 6)
    }
    rug.apply_translation([0, 0, 2.1])
    data = draft(shell=floor, rug=rug, **items)  # type: ignore[arg-type]
    result = check(data, tmp_path)
    assert result.passed, result.problems
