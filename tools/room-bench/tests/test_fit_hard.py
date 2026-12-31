"""Compare returned GLB poses to independent truth, including unchanged starts."""

import io
import json
from itertools import product

import numpy as np
import pytest
import trimesh
from agent.geometry import Frame
from noisy import direction, noisy, views
from scipy.spatial.transform import Rotation
from sim.room import Box
from test_fit import assemble

from room_bench import fit
from room_bench.model import Model, Row, move_node

CENTER = (0.0, 0.35, 0.0)
SIZE = (0.8, 0.7, 0.5)


def scene(case: str) -> tuple[bytes, list[Frame]]:
    floor = Box("floor", (0, -0.05, 0), (6, 0.1, 6), 0xAAAAAA)
    box = Box("target", CENTER, SIZE, 0xAC6632)
    truth = [floor, box]
    model = Model(
        {"shell": assemble([floor]), "target": assemble([box])},
        [
            {
                "name": "shell",
                "class": "shell",
                "movable": False,
                "massKg": 0,
                "material": "stone",
                "collision": "static",
            },
            {
                "name": "target",
                "class": "crate",
                "movable": True,
                "massKg": 5,
                "material": "wood",
                "collision": ["hull"],
            },
        ],
    )
    if case == "draft":
        radius = 0.025
        corners = np.array(list(product((-1, 1), repeat=3))) * (
            np.array(SIZE) * [1.05, 1, 1] / 2 - radius
        )
        sphere = trimesh.creation.icosphere(subdivisions=1, radius=radius)
        body = trimesh.convex.convex_hull(
            np.vstack([p + sphere.vertices for p in corners]) + CENTER
        )
        handle = assemble([Box("handle", (0, 0.47, 0.265), (0.24, 0.025, 0.03), 0)])
        combined = trimesh.util.concatenate([body, handle])
        assert isinstance(combined, trimesh.Trimesh)
        model.meshes["target"] = combined
    if case == "clutter":
        neighbor = Box("neighbor", (0.65, 0.29, 0), (0.5, 0.58, 0.5), 0x306090)
        wall = Box("wall", (0, 1, -0.3), (6, 2, 0.1), 0xAAAAAA)
        truth.extend([neighbor, wall])
        shell = trimesh.util.concatenate(
            [
                assemble([floor]).apply_translation([0, -0.015, 0]),
                assemble([wall]).apply_translation([0, 0, -0.020]),
            ]
        )
        assert isinstance(shell, trimesh.Trimesh)
        model.meshes["shell"] = shell
        model.meshes["neighbor"] = assemble([neighbor])
        model.rows.append({**model.rows[0], "class": "cabinet", "name": "neighbor"})
    model.meshes["hull"] = model.meshes["target"].convex_hull
    return model.encode(), views(truth, CENTER)


def error(data: bytes) -> tuple[float, float]:
    m = trimesh.load_scene(io.BytesIO(data), file_type="glb", process=False).graph["target"][0]
    return (
        float(np.linalg.norm(m[:3] @ [*CENTER, 1.0] - CENTER) * 1000),
        float(np.rad2deg(Rotation.from_matrix(m[:3, :3]).magnitude())),
    )


def summary(trials: list[Row]) -> Row:
    final = np.array([t["end"] for t in trials])
    worse = final > np.array([t["start"] for t in trials])
    return {
        "median": np.median(final, axis=0).tolist(),
        "worst": np.max(final, axis=0).tolist(),
        "refused": sum(not t["kept"] for t in trials),
        "positionWorse": int(worse[:, 0].sum()),
        "angleWorse": int(worse[:, 1].sum()),
        "bothWorse": int(worse.all(1).sum()),
        "worseDespiteGain": int(worse.any(1).sum()),
        "examples": [t for t, regressed in zip(trials, worse.any(1), strict=True) if regressed],
    }


@pytest.mark.parametrize("case", ["noisy", "draft", "clutter"])
def test_starts(case: str, monkeypatch: pytest.MonkeyPatch) -> None:
    base, cameras = scene(case)
    old: list[Row] = []
    new: list[Row] = []
    # Capture the same serialized candidate to replay the original acceptance
    # rule without a second solver run. Truth is used only after fit returns.
    candidate = b""

    def capture(data: bytes, name: str, matrix: fit.F) -> bytes:
        nonlocal candidate
        candidate = move_node(data, name, matrix)
        return candidate

    monkeypatch.setattr(fit, "move_node", capture)
    for i in range(20):
        rng = np.random.default_rng(4100 + i)
        mm = rng.uniform(1, 20) if i < 10 else rng.uniform(50, 100)
        deg = rng.uniform(0.1, 2) if i < 10 else rng.uniform(5, 10)
        m = np.eye(4)
        m[:3, :3] = Rotation.from_rotvec(np.deg2rad(deg) * direction(rng)).as_matrix()
        m[:3, 3] = CENTER + mm / 1000 * direction(rng) - m[:3, :3] @ CENTER
        start = move_node(base, "target", m)
        before = error(start)
        assert before == pytest.approx((mm, deg))
        candidate = b""
        try:
            result, r = fit.fit(start, noisy(cameras, 5100 + i), "target")
        except ValueError as exc:
            print(case, i, "refused", exc)
            result, r = start, {"kept": False, "beforeMm": None, "candidateMm": None}
        gain = r["beforeMm"] is not None and r["candidateMm"] < r["beforeMm"]
        if r["kept"]:
            assert gain and result == candidate
        else:
            assert result == start
        for trials, kept, output in (
            (old, gain, candidate if gain else start),
            (new, r["kept"], result),
        ):
            trials.append(
                {
                    "trial": i,
                    "kept": kept,
                    "start": before,
                    "end": error(output),
                    "reservedMm": [r["beforeMm"], r["candidateMm"]],
                }
            )
    baseline, guarded = summary(old), summary(new)
    print(case, "median-only", json.dumps(baseline), "guarded", json.dumps(guarded))
    assert baseline["worseDespiteGain"] > 0
    assert guarded["worseDespiteGain"] == 0
    assert all(t["kept"] for t in new[10:])
    assert np.isfinite([t["end"] for t in new]).all()
