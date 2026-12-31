"""Faults injected in the model only. Every depth map comes from the live box simulator."""

import json
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
import trimesh
from agent.geometry import Frame
from conftest import scene_bytes
from scipy.spatial.transform import Rotation
from sim.room import BASE, Box, look, render

from room_bench import __main__ as cli
from room_bench.fit import fit
from room_bench.inputs import prepare
from room_bench.model import Model, Row, load_glb, move_node


def assemble(boxes: list[Box]) -> trimesh.Trimesh:
    parts = []
    for box in boxes:
        part = trimesh.creation.box(extents=box.size)
        part.apply_translation(box.center)
        parts.append(part)
    mesh = trimesh.util.concatenate(parts)
    assert isinstance(mesh, trimesh.Trimesh)
    return mesh


def example(
    case: str, *, size: float = 1.0, displaced: bool = True
) -> tuple[bytes, list[Frame], trimesh.Trimesh]:
    boxes = [Box("crate", (0, 0.5, 0), (1.2, 1.0, 0.7), 0xBA7632)]
    eyes = [(1.6, 1.6, 2.0), (-1.6, 1.3, 2.0), (1.7, 1.7, -1.6), (-1.8, 1.4, -1.8)]
    if case == "table":
        boxes = [b for b in BASE if b.name == "table"]
    truth = assemble(boxes)
    center = truth.bounds.mean(0)
    floor = Box("floor", (0, -0.05, 0), (8, 0.1, 8), 0xC7C7C7)
    room = [floor, *boxes]
    meshes = {"shell": assemble([floor])}
    rows: list[Row] = [
        {
            "name": "shell",
            "class": "shell",
            "massKg": 0,
            "movable": False,
            "material": "stone",
            "collision": "static",
        },
        {
            "name": "target",
            "class": case,
            "massKg": 10,
            "movable": True,
            "material": "wood",
            "collision": ["hull"],
        },
    ]
    delta = np.array([0.06, 0.0, 0.08])
    if case == "half":
        # One side of the front face is behind a separate object. A front-on
        # view contains no evidence for either sideways or vertical movement.
        occluder = Box("panel", (0.45, 0.5, 0.47), (0.9, 1.4, 0.08), 0x336699)
        room.append(occluder)
        meshes["panel"] = assemble([occluder])
        rows.append(
            {
                "name": "panel",
                "class": "screen",
                "massKg": 1,
                "movable": False,
                "material": "metal",
                "collision": "static",
            }
        )
        eyes = [(0.0, 0.0, 2.0), (0.0, 0.0, 2.4)]
        delta = np.array([0.0, 0.0, 0.10])
    if case == "table":
        eyes += [(2.0, 0.05, 0.4), (-2.0, 0.05, -0.4)]
    target = truth.copy()
    if displaced:
        r = Rotation.from_euler("y", 10, degrees=True).as_matrix()
        target.vertices = (target.vertices - center) @ r.T * size + center + delta
    meshes["target"] = target
    meshes["hull"] = target.convex_hull
    cameras = []
    for i, eye in enumerate(eyes):
        pose = look(tuple(eye + center), tuple(center))
        k = (92.16, 92.16, 64.0, 36.0)
        rgb, depth = render(room, pose, 72, intrinsics=k)
        cameras.append(Frame(str(i), pose, k, rgb, depth, simulated=True))
    return Model(meshes, rows).encode(), cameras, truth


@pytest.mark.parametrize("case", ["crate", "table", "half"])
def test_recovery(case: str) -> None:
    data, cameras, truth = example(case)
    output, report = fit(data, cameras, "target")
    before, after = load_glb(data), load_glb(output)
    original = before.meshes["target"]
    corrected = after.meshes["target"]
    shift = np.linalg.norm(corrected.bounds.mean(0) - truth.bounds.mean(0))
    turn, _ = Rotation.align_vectors(
        corrected.vertices - corrected.bounds.mean(0), truth.vertices - truth.bounds.mean(0)
    )
    degrees = np.rad2deg(turn.magnitude())
    print(case, "center mm", shift * 1000, "angle deg", degrees, report)
    assert np.linalg.norm(original.bounds.mean(0) - truth.bounds.mean(0)) == pytest.approx(0.1)
    planted, _ = Rotation.align_vectors(
        original.vertices - original.bounds.mean(0), truth.vertices - truth.bounds.mean(0)
    )
    assert np.rad2deg(planted.magnitude()) == pytest.approx(10)
    assert report["kept"] and report["afterMm"] < report["beforeMm"]
    assert report["afterMm"] < 5 and shift < 0.01 and degrees < 2
    assert np.allclose(after.meshes["hull"].bounds, corrected.bounds)
    assert np.array_equal(before.meshes["shell"].vertices, after.meshes["shell"].vertices)
    if case == "half":
        assert {"x", "y", "rz"} <= set(report["frozen"])
        assert report["translationM"][:2] == [0.0, 0.0]
        assert 0.35 < report["observed"]["+z"] < 0.65
        assert report["observed"]["-z"] == 0
        assert np.array_equal(before.meshes["panel"].vertices, after.meshes["panel"].vertices)


def test_scale() -> None:
    data, cameras, _ = example("crate", size=0.94)
    _, report = fit(data, cameras, "target", scale=True)
    print("scale", report)
    assert report["scale"] == pytest.approx(1 / 0.94, abs=0.01)


def test_decline_worse_pose() -> None:
    data, cameras, _ = example("half", displaced=False)
    for camera in cameras:
        y, x = np.indices(camera.depth.shape)
        camera.depth[((x + 2 * y) % 5 != 0) & (camera.depth > 0)] -= 50
    output, report = fit(data, cameras, "target")
    assert not report["kept"] and output == data
    assert report["candidateMm"] > report["beforeMm"] == report["afterMm"]


def test_refused() -> None:
    data, cameras, _ = example("crate")
    for name in ("absent", "shell", "hull"):
        with pytest.raises(ValueError, match="named object"):
            fit(data, cameras, name)
    with pytest.raises(ValueError, match="training"):
        fit(data, [], "target")
    with pytest.raises(ValueError, match="simulated"):
        fit(data, [replace(cameras[0], simulated=False)], "target")
    with pytest.raises(ValueError, match="pixels"):
        fit(data, [replace(cameras[0], depth=np.zeros_like(cameras[0].depth))], "target")


def test_command(
    room: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    job = prepare(room, tmp_path / "job", "C")
    monkeypatch.chdir(job.work)
    monkeypatch.setattr(cli, "TRAINING", job.training)
    monkeypatch.setattr(sys, "argv", ["room-bench", "fit", "box"])
    monkeypatch.setenv("ROOM_ROUTE", "A")
    with pytest.raises(SystemExit):
        cli.main()
    monkeypatch.setenv("ROOM_ROUTE", "C")
    offset = np.eye(4)
    offset[2, 3] = -0.1
    original = move_node(scene_bytes(), "box", offset)
    Path("room.glb").write_bytes(original)
    assert cli.main() == 0
    report = json.loads(capsys.readouterr().out)
    assert report["kept"] and report["output"] == "fit.glb"
    result = Path("fit.glb").read_bytes()
    assert result != original and Path("room.glb").read_bytes() == original
    assert cli.main() == 1
    assert "exists" in json.loads(capsys.readouterr().out)["error"]
    assert Path("fit.glb").read_bytes() == result
    win, refused = [json.loads(s) for s in Path("tools.jsonl").read_text().splitlines()]
    assert win["result"]["kept"] and win["tool"] == "fit"
    assert set(win["before"]) == set(win["after"]) == {"psnr", "lpips", "depthMm"}
    assert win["after"]["depthMm"] < win["before"]["depthMm"]
    assert refused["error"] and refused["before"] == refused["after"]
    print("fit training", win["before"], "->", win["after"])


def test_reserved_pixels_only_decide_acceptance() -> None:
    data, cameras, _ = example("half")
    output, report = fit(data, cameras, "target", scale=True)
    for f in cameras:
        y, x = np.indices(f.depth.shape)
        f.depth[((x + 2 * y) % 5 == 0) & (f.depth > 0)] += 5
    altered, second = fit(data, cameras, "target", scale=True)
    assert "scale" in report["frozen"]
    assert report["kept"] and second["kept"] and output == altered
    assert second["afterMm"] > report["afterMm"]


def test_occluded() -> None:
    data, cameras, _ = example("half")
    # Keep only depth from the foreground panel. Nothing is left for the target.
    for f in cameras:
        f.depth[:, :40] = 0
        assert f.depth.any()
    with pytest.raises(ValueError, match="pixels"):
        fit(data, cameras, "target")


def test_raw_draft() -> None:
    data, cameras, _ = example("crate")
    draft = trimesh.Scene()
    model = load_glb(data)
    for key in ("target", "shell"):
        draft.add_geometry(model.meshes[key], node_name=key)
    raw = bytes(draft.export(file_type="glb"))  # type: ignore[no-untyped-call]
    out, report = fit(raw, cameras, "target")
    assert report["kept"] and set(load_glb(out).meshes) == {"target", "shell"}
