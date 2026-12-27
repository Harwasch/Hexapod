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
