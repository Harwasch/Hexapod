from pathlib import Path

import numpy as np
import pytest
from test_solid import Mesh, box, draft, join, table

from room_bench.gate import Gate
from room_bench.model import GlbEditor, Row, load_glb, move_node
from room_bench.solid import LIMITS, check


def marked(mesh: Mesh, kind: str = "plant", reason: str = "Open leaves", **others: Mesh) -> bytes:
    edit = GlbEditor(draft(green=mesh, **others))  # type: ignore[arg-type]
    node = next(n for n in edit.doc["nodes"] if n.get("name") == "green")
    node["extras"].update({"class": kind, "leafy": reason})
    return edit.encode()


def cards() -> Mesh:
    parts = []
    for i, angle in enumerate(np.arange(16) * np.pi / 8):
        y = 0.32 + 0.12 * (i % 3)
        tip = np.array([0.32 * np.cos(angle), y + 0.14, 0.32 * np.sin(angle)])
        edge = np.array([-0.05 * np.sin(angle), 0, 0.05 * np.cos(angle)])
        base = np.array([0, y, 0])
        parts.append(
            Mesh(
                [base - edge, base + edge, tip + edge, tip - edge],
                [[0, 1, 2], [2, 3, 0]],
                process=False,
            )
        )
    return join(*parts)


def plant() -> Mesh:
    return join(box(), box(y=0.2, size=(0.03, 0.38, 0.03)), cards())


@pytest.mark.parametrize("where", ["floor", "table", "wall", "neighbour"])
def test_leafy(tmp_path: Path, where: str) -> None:
    others: Row = {}
    mesh = plant()
    if where == "wall":
        mesh.apply_translation([-1.72, 0, 0])
    if where == "neighbour":
        others["unit"] = box(0.38, 0, 0, (0.2, 1, 0.4))
    if where == "table":
        others["table"] = table()
        mesh.apply_translation([0, 0.66, 0])
    data = marked(mesh, **others)
    result = check(data, tmp_path)
    assert result.passed, result.problems
    assert result.leafyReasons == {"green": "Open leaves"}
    assert GlbEditor(result.data).binary.startswith(GlbEditor(data).binary)
    model = load_glb(result.data, final=True)
    children = model.rows[1]["collision"]
    assert len(children) == 3
    pot, stem, crown = [model.meshes[k] for k in children]
    assert all(p.is_volume and p.is_convex for p in (pot, stem, crown))
    visible = model.meshes["green"]
    for part, expected in zip(
        [pot, stem], visible.split(only_watertight=False, repair=False)[:2], strict=True
    ):
        assert np.max(abs(part.bounds - expected.bounds)) <= LIMITS.shape_gap
    hull = Mesh(visible.vertices[16:], [], process=False).convex_hull
    assert hull.contains(crown.vertices).all()
    coverage = result.foliage["green"]
    assert coverage["bulk"] == pytest.approx(crown.volume / hull.volume)
    assert coverage["height"] == pytest.approx(crown.extents[1] / hull.extents[1])
    assert (
        coverage["height"] >= LIMITS.leaf_height > 0.5
        and coverage["bulk"] >= LIMITS.leaf_bulk > 0.5
    )
    if where in ("wall", "neighbour"):
        (warning,) = result.warnings
        assert warning["objects"] == ["green", "shell" if where == "wall" else "unit"]
        assert warning["mm"] == pytest.approx(40, abs=0.01)
    else:
        assert not result.warnings
    replay = check(result.data, tmp_path / "fresh", embedded=True)
    assert replay.passed and replay.warnings == result.warnings and replay.foliage == result.foliage


def test_strict_parts(tmp_path: Path) -> None:
    result = check(marked(plant().apply_translation([0, 0.02, 0])), tmp_path)
    assert result.problems[0]["kind"] == "floating"
    data = check(marked(plant()), tmp_path).data
    children = load_glb(data, final=True).rows[1]["collision"]
    for i, dx in [(0, 0.009), (1, -0.01), (-1, 0.15)]:
        delta = np.eye(4)
        delta[0, 3] = dx
        bad = check(move_node(data, children[i], delta), tmp_path, embedded=True)
        assert any(p["kind"] in ("solid", "fit") for p in bad.problems)
    strict = check(draft(green=plant()), tmp_path)
    assert not strict.passed or len(load_glb(strict.data, final=True).rows[1]["collision"]) > 3


@pytest.mark.parametrize("reason", ["", " ", "a" * (LIMITS.reasons + 1)])
def test_leaf_reason(tmp_path: Path, reason: str) -> None:
    result = check(marked(plant(), reason=reason), tmp_path)
    assert any(p["kind"] == "reason" and "leafy" in p["text"] for p in result.problems)


@pytest.mark.parametrize("kind", ["sofa", "plant"])
def test_furniture(tmp_path: Path, kind: str) -> None:
    sofa = join(box(size=(2, 0.5, 1)), box(y=0.5, z=0.4, size=(2, 0.4, 0.2)))
    result = check(marked(sofa, kind), tmp_path)
    assert not result.passed and ("class" if kind == "sofa" else "leaf") in result.summary()


def test_leaf_report(tmp_path: Path) -> None:
    gate = Gate(tmp_path, tmp_path / "cache", tmp_path / "unused")
    data = marked(plant(), unit=box(0.38, 0, 0, (0.2, 1, 0.4)))
    for cmd in [b"S", b"C", b"P"]:
        report, _, row = gate.evaluate(cmd, data)
        assert len(report["warnings"]) == 1
        if cmd != b"C":
            assert report["leafyReasons"] == {"green": "Open leaves"}
        if row:
            assert row["warnings"] == report["warnings"] and row["foliage"] == report["foliage"]


def test_many_cards_and_base(tmp_path: Path) -> None:
    # A flat foot at the bottom is a support, even though it is an open sheet.
    base = box(y=-0.2, size=(0.5, 0.2, 0.5))
    base.update_faces(base.face_normals[:, 1] > 0)
    foliage = join(*(cards().apply_translation([0, i * 0.012, 0]) for i in range(10)))
    mesh = join(base, box(y=0.02), foliage)
    result = check(marked(mesh), tmp_path)
    assert result.passed, result.problems
    model = load_glb(result.data, final=True)
    children = model.rows[1]["collision"]
    assert len(children) == 3
    assert min(model.meshes[key].bounds[0, 1] for key in children) == pytest.approx(0.0)
    assert check(result.data, tmp_path, embedded=True).passed


def blades(arch: float, fold: float = 0) -> Mesh:
    result = []
    for i, a in enumerate(np.arange(16) * np.pi / 8):
        t = np.linspace(0, 1, 7)
        r = 0.32 * t
        c = np.column_stack(
            [
                r * np.cos(a),
                0.32 + 0.12 * (i % 3) + 0.14 * t + arch * 4 * t * (1 - t),
                r * np.sin(a),
            ]
        )
        edge = 0.05 * np.array([-np.sin(a), 0, np.cos(a)])
        rows = [c - edge, c + [0, fold, 0], c + edge] if fold else [c - edge, c + edge]
        ids = np.concatenate([np.arange(6) + j * 7 for j in range(len(rows) - 1)])[:, None]
        result.append(
            Mesh(np.vstack(rows), np.vstack([ids + [0, 7, 8], ids + [8, 1, 0]]), process=False)
        )
    return join(*result)


@pytest.mark.parametrize("arch,fold", [(0, 0), (0.005, 0), (0.02, 0), (0.06, 0), (-0.05, 0.035)])
def test_bent_leaves(tmp_path: Path, arch: float, fold: float) -> None:
    data = marked(join(box(), box(y=0.2, size=(0.03, 0.38, 0.03)), blades(arch, fold)))
    result = check(data, tmp_path)
    assert result.passed, result.problems
    assert result.foliage["green"]["pieces"] == 1
    assert check(result.data, tmp_path, embedded=True).passed


def test_thin_closed(tmp_path: Path) -> None:
    thin = [
        box(0.18 * np.cos(a), 0.35 + 0.1 * (i % 3), 0.18 * np.sin(a), (0.1, 0.001, 0.06))
        for i, a in enumerate(np.arange(16) * np.pi / 8)
    ]
    result = check(marked(join(box(), box(y=0.2, size=(0.03, 0.38, 0.03)), *thin)), tmp_path)
    assert result.passed, result.problems
    assert check(result.data, tmp_path, embedded=True).foliage == result.foliage


def test_open_pot() -> None:
    from room_bench import _leafy

    pot = box()
    pot.update_faces(pot.face_normals[:, 1] < 0.9)
    base, _ = _leafy.split(join(pot, blades(0.06)), np.eye(3), np.array([0.0, -1.0, 0.0]), LIMITS)
    assert base is not None and base.area == pytest.approx(pot.area)


@pytest.mark.parametrize("style", ["panels", "thin", "throw"])
def test_disguised_sofa(tmp_path: Path, style: str) -> None:
    panels = []
    for y in (0.52, 0.56, 0.60):
        panel = box(y=y, size=(1.9, 0.001, 0.95))
        if style == "panels":
            panel.update_faces(panel.face_normals[:, 1] > 0.9)
        panels.append(panel)
    if style == "throw":
        panels = [panels[0], cards()]
    data = marked(join(box(size=(2, 0.5, 1)), *panels))
    result = check(data, tmp_path)
    assert not result.passed and "leaf" in result.summary()


def foliage_patch(center: np.ndarray, a: float, i: int) -> Mesh:
    t = 0.03 * np.array([-np.sin(a), 0, np.cos(a)])
    o = np.array([np.cos(a), 0.3 * (i % 2), np.sin(a)])
    o *= 0.03 / np.linalg.norm(o)
    return Mesh(
        [center - t - o, center + t - o, center + t + o, center - t + o],
        [[0, 1, 2], [2, 3, 0]],
        process=False,
    )


@pytest.mark.parametrize("candle", [True, False])
def test_wreath(tmp_path: Path, candle: bool) -> None:
    import trimesh

    ring = trimesh.creation.torus(0.2, 0.012)
    ring.apply_transform(trimesh.transformations.rotation_matrix(np.pi / 2, [1, 0, 0]))  # type: ignore[no-untyped-call]
    ring.apply_translation([0, -ring.bounds[0, 1], 0])
    greenery = join(
        ring,
        *(
            foliage_patch(np.array([0.2 * np.cos(a), 0.02 + 0.02 * (i % 3), 0.2 * np.sin(a)]), a, i)
            for i, a in enumerate(np.arange(40) * np.pi / 20)
        ),
    )
    extra: Row = {"candle": box(size=(0.08, 0.2, 0.08))} if candle else {}
    result = check(marked(greenery, "wreath", **extra), tmp_path)
    assert result.passed, result.problems
    stats = result.foliage["green"]
    assert 2 <= stats["pieces"] <= LIMITS.leaf_pieces and stats["bulk"] >= LIMITS.leaf_bulk
    replay = check(result.data, tmp_path, embedded=True)
    assert replay.passed and replay.foliage == result.foliage
    children = load_glb(result.data, final=True).rows[1]["collision"]
    for child in children[-int(stats["pieces"]) :]:
        shift = np.eye(4)
        shift[1, 3] = 0.1
        assert not check(move_node(result.data, child, shift), tmp_path, embedded=True).passed


@pytest.mark.parametrize("vines", [False, True])
def test_trailing(tmp_path: Path, vines: bool) -> None:
    # Follow the top and turn down just beyond the front edge.
    path = [(0.71, 0.05 + i * 0.04) for i in range(13)] + [
        (0.66 - i * 0.04, 0.57) for i in range(13)
    ]
    parts = [
        foliage_patch(np.array([0.008 * (i % 3), y, z]), i * 0.7, i)
        for i, (y, z) in enumerate(path)
    ]
    leaves = join(*parts)
    if vines:
        data = marked(join(leaves, box(0, 0.66, 0.05, (0.25, 0.2, 0.25))), "vine", table=table())
    else:
        data = marked(leaves, "garland", shelf=box(y=0.6, size=(1.2, 0.06, 1)))
        edit = GlbEditor(data)
        for node in edit.doc["nodes"]:
            if node.get("name") in ("green", "shelf"):
                node["extras"].update(movable=False, massKg=0, fixedReason="Mounted along the edge")
        data = edit.encode()
    result = check(data, tmp_path)
    assert result.passed, result.problems
    stats = result.foliage["green"]
    assert stats["pieces"] == 2
    model = load_glb(result.data, final=True)
    pieces = [model.meshes[key] for key in model.rows[1]["collision"][-2:]]
    hulls = [join(*group).convex_hull for group in (parts[:13], parts[13:])]
    assert stats["bulk"] == pytest.approx(
        sum(p.volume for p in pieces) / sum(h.volume for h in hulls)
    )
    assert stats["height"] == pytest.approx(join(*pieces).extents[1] / leaves.extents[1])
    assert all(any(h.contains(p.vertices).all() for h in hulls) for p in pieces)
    replay = check(result.data, tmp_path, embedded=True)
    assert replay.passed and replay.foliage == result.foliage


def test_hollow_pot() -> None:
    import trimesh

    from room_bench import _leafy

    # A thin-walled container is still the support, even with very little solid volume.
    profile = np.array([[0, 0], [0.06, 0], [0.06, 0.14], [0.059, 0.14], [0.059, 0.001], [0, 0.001]])
    pot = trimesh.creation.revolve(profile)
    base, _ = _leafy.split(join(pot, blades(0.06)), np.eye(3), np.array([0.0, -1.0, 0.0]), LIMITS)
    assert base is not None and base.area == pytest.approx(pot.area)
