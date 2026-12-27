from pathlib import Path

import numpy as np
import pytest
from test_mesh_lods import context

import mesh_refine as refine
from contracts import StageContext


def test_detail_starts_at_parent_and_never_runs_mapper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    commands: list[list[str]] = []
    ctx = context(tmp_path, improve="detail")
    monkeypatch.setattr(StageContext, "run", lambda self, argv: commands.append(argv))
    monkeypatch.setattr(refine, "adjust", lambda root: None)
    monkeypatch.setattr(refine, "adaptive", lambda root: None)
    monkeypatch.setattr(refine, "weights", lambda root: None)
    refine.improve(ctx)
    assert [c[0] for c in commands] == [
        "InterfaceCOLMAP",
        "DensifyPointCloud",
        "RefineMesh",
        "TextureMesh",
    ]
    assert "neighbors.txt" in commands[1] and "--max-resolution" in commands[1]
    assert "adaptive.ply" in commands[2] and "--close-holes" in commands[2]
    for cmd in commands[1:3]:
        assert cmd[cmd.index("--resolution-level") + 1] == "0"


def test_error_subdivision_preserves_neighbors_and_replaces_only_bad_centres() -> None:
    vertices = np.asarray(
        [[x, y, 0] for i in range(3) for x, y in [(i, 0), (i + 1, 0), (i, 1)]], float
    )
    faces = np.arange(9).reshape(3, 3)
    target = vertices[faces].mean(axis=1)
    target[:, 2] = [0.001, 0.014, 0.05]
    out, tri = refine.split(vertices, faces, target, 0.01, 0.04)
    assert len(tri) == 7
    np.testing.assert_array_equal(out[:9], vertices)
    np.testing.assert_allclose(out[-2:, 2], [0, 0.05])
    np.testing.assert_array_equal(tri[0], faces[0])
    assert np.isfinite(out).all()


def test_focus_intersection_uses_calibrated_frustum() -> None:
    assert refine.sees(np.array([0, 0, 2]), 0.5, (1.0, 1.0, 0.5, 0.5))
    assert not refine.sees(np.array([0, 0, -2]), 0.5, (1.0, 1.0, 0.5, 0.5))
    assert not refine.sees(np.array([1.5, 0, 2]), 0.25, (1.0, 1.0, 0.5, 0.5))
    assert refine.sees(np.array([1.1, 0, 2]), 0.25, (1.0, 1.0, 0.5, 0.5))


def test_stitch_keeps_shared_edges_and_tapers_border() -> None:
    vertices = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0], [2, 0, 0]], float)
    faces = np.array([[0, 1, 2], [2, 1, 3], [1, 4, 3]])
    target = vertices[faces].mean(1) + np.array([0, 0, 0.04])
    out, tri, mask = refine.stitch(vertices, faces, target, (np.zeros(3), 0.8), 0.4)
    np.testing.assert_array_equal(mask, [True, True, False])
    np.testing.assert_array_equal(out[:5], vertices)
    assert out[5, 2] == 0.04 and 0 < out[6, 2] < 0.04
    assert len(tri) == 6
    assert any({1, 3}.issubset(set(t)) for t in tri)
    with pytest.raises(ValueError, match="no surface"):
        refine.stitch(vertices, faces, target, (np.ones(3) * 20, 1.0), 0.2)


def test_merge_keeps_external_material_and_indices(tmp_path: Path) -> None:
    from test_mesh_lods import textured_obj

    parent = textured_obj(tmp_path, "atlas", 1, 2)
    patch = textured_obj(tmp_path / "local", "patch", 1, 3)
    refine.merge(
        parent,
        patch,
        np.array([True, False]),
        np.arange(5),
        np.array([[0, 0, 0], [0.5, 1, 0], [1, 0, 0], [1.5, 1, 0], [2, 0, 0]]),
    )
    lines = parent.read_text().splitlines()
    assert [line for line in lines if line.startswith("f ")][:2] == [
        "f 2/1 3/2 4/3",
        "f 1/4 2/5 3/6",
    ]
    assert parent.with_suffix(".mtl").read_text().count("map_Kd ") == 2
