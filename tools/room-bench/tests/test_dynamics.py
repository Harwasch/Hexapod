"""Known placements in small simulated rooms. Cameras see the unperturbed truth."""

import json
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
import trimesh
from agent.geometry import Frame
from agent.rendering import depth_errors, render
from conftest import scene_bytes
from noisy import noisy, perturb_training, views
from sim.room import Box
from test_fit import assemble

from room_bench import __main__ as cli
from room_bench.inputs import prepare
from room_bench.model import Model, load_glb, move_node
from room_bench.overlaps import overlaps
from room_bench.physics import physics

FLOOR = Box("shell", (0, -0.05, 0), (6, 0.1, 6), 0xCCCCCC)
BOX = Box("crate", (0, 0.35, 0), (0.8, 0.7, 0.5), 0xAC6332)


def draft(
    boxes: list[Box], *, fixed: tuple[str, ...] = (), target: trimesh.Trimesh | None = None
) -> tuple[bytes, list[Frame]]:
    model = Model({}, [])
    for box in boxes:
        movable = box.name != "shell" and box.name not in fixed
        mesh = target if box.name == "crate" and target is not None else assemble([box])
        model.meshes[box.name] = mesh
        model.rows.append(
            {
                "name": box.name,
                "class": box.name,
                "movable": movable,
                "material": "wood" if movable else "stone",
                "massKg": 5 if movable else 0,
                "massSource": "estimated",
            },
        )
    data = model.encode(draft=True)
    return data, noisy(views(boxes, BOX.center), 7100)


def translate(data: bytes, name: str, x: float = 0.0, y: float = 0.0) -> bytes:
    t = np.eye(4)
    t[:2, 3] = [x, y]
    return move_node(data, name, t)


@pytest.mark.parametrize("mm", [5, 10, 30, 80])
def test_floor(mm: int) -> None:
    data, cameras = draft([FLOOR, BOX])
    planted = translate(data, "crate", y=-mm / 1000)
    unchanged, report = overlaps(planted, cameras)
    print("planted", mm, "mm", report)
    assert unchanged == planted
    if mm <= 5:
        assert not report["pairs"]
        return
    (pair,) = report["pairs"]
    assert {pair["a"], pair["b"]} == {"shell", "crate"}
    assert pair["mm"] == pytest.approx(mm, abs=0.1)
    if mm > 50:
        with pytest.raises(ValueError, match="5 cm") as refusal:
            overlaps(planted, cameras, fix=True)
        print(refusal.value)
        return
    result, fix = overlaps(planted, cameras, fix=True)
    print("correction", fix)
    move = fix["moves"]["crate"]
    assert move["shiftM"] == pytest.approx([0, mm / 1000, 0], abs=1e-4)
    assert move["afterMm"] <= move["beforeMm"] + move["noiseMm"]
    assert not overlaps(result, cameras)[1]["pairs"]
    assert np.array_equal(
        load_glb(result).meshes["shell"].vertices, load_glb(data).meshes["shell"].vertices
    )


def test_neighbor() -> None:
    neighbor = Box("neighbor", (0.65, 0.35, 0), (0.5, 0.7, 0.5), 0x307050)
    data, cameras = draft([FLOOR, BOX, neighbor], fixed=("neighbor",))
    result, fix = overlaps(translate(data, "crate", x=0.03), cameras, fix=True)
    print("neighbor", fix)
    assert set(fix["moves"]) == {"crate"}
    assert fix["moves"]["crate"]["shiftM"] == pytest.approx([-0.03, 0, 0], abs=1e-4)
    assert not overlaps(result, cameras)[1]["pairs"]


def test_no_safe_fix() -> None:
    # The shell is wrong. Pushing the accurately placed crate upwards
    # would resolve geometry but would contradict the measured top face.
    data, cameras = draft([FLOOR, BOX])
    planted = translate(data, "shell", y=0.04)
    with pytest.raises(ValueError, match="beyond noise") as refusal:
        overlaps(planted, cameras, fix=True)
    print(refusal.value)
    with pytest.raises(ValueError, match="visible depth"):
        overlaps(planted, [replace(c, depth=np.ones_like(c.depth)) for c in cameras], fix=True)
    data, cameras = draft([FLOOR, BOX], fixed=("crate",))
    with pytest.raises(ValueError, match="fixed pair"):
        overlaps(translate(data, "crate", y=-0.03), cameras, fix=True)


def test_gravity() -> None:
    boxes = [
        FLOOR,
        Box("stable", (-1, 0.2, 0), (0.5, 0.4, 0.5), 0x446633),
        Box("floating", (0, 0.5, 0), (0.4, 0.4, 0.4), 0xAA6633),
        Box("stand", (0.8, 0.3, 0), (0.4, 0.6, 0.5), 0x393939),
        Box("tipping", (1.10, 1.0, 0), (0.4, 0.8, 0.4), 0x336699),
    ]
    data, cameras = draft(boxes, fixed=("stand",))
    output, report = physics(data, cameras)
    scores = []
    for source in (data, output):
        visible = load_glb(source).geometry()
        scores.append(
            float(np.nanmedian([depth_errors(f, render(visible, f)[1]) for f in cameras]))
        )
    assert scores[0] == scores[1] and scores[0] > 0
    print("gravity", report, "median noisy depth error mm before and after", scores)
    assert report["seconds"] == 3 and report["overlaps"] == []
    stable, floating, tipping = [
        report["objects"][key] for key in ("stable", "floating", "tipping")
    ]
    assert stable["stable"] and stable["movedMm"] < 10 and stable["tippedDeg"] < 2
    assert not floating["stable"] and floating["movedMm"] >= 300 and floating["tippedDeg"] < 2
    assert not tipping["stable"] and tipping["tippedDeg"] > 45
    assert all(obj["supportedBy"] == ["shell"] for obj in (stable, floating, tipping))
    model = load_glb(output, final=True)
    assert len(model.geometry()) == len(boxes)
    for row in model.rows:
        if row["movable"]:
            (hull,) = row["collision"]
            assert np.allclose(model.meshes[hull].bounds, model.meshes[row["name"]].bounds)


def test_concave() -> None:
    # A single closed L-shaped solid, not two pre-split convex meshes.
    xy = np.array([[0.0, 0.0], [0.8, 0.0], [0.8, 0.2], [0.2, 0.2], [0.2, 0.7], [0.0, 0.7]])
    faces = np.array([[0, 1, 3], [1, 2, 3], [0, 3, 5], [3, 4, 5]])
    mesh = trimesh.creation.extrude_triangulation(xy, faces, 0.5)
    mesh.apply_translation([-0.4, 0, -0.25])
    data, _ = draft([FLOOR, BOX], target=mesh)
    truth = [
        FLOOR,
        Box("base", (0, 0.1, 0), (0.8, 0.2, 0.5), 0xAC6332),
        Box("post", (-0.3, 0.45, 0), (0.2, 0.5, 0.5), 0xAC6332),
    ]
    cameras = noisy(views(truth, BOX.center), 7100)
    output, report = physics(data, cameras)
    print("CoACD", report)
    assert report["objects"]["crate"]["parts"] >= 2
    assert report["objects"]["crate"]["stable"]
    load_glb(output, final=True)


def test_invalid() -> None:
    data, cameras = draft([FLOOR, BOX], fixed=("crate",))
    with pytest.raises(ValueError, match="no movable"):
        physics(data, cameras)
    mesh = assemble([BOX])
    mesh.update_faces(np.arange(len(mesh.faces) - 1))
    broken, _ = draft([FLOOR, BOX], target=mesh)
    for tool in (overlaps, physics):
        with pytest.raises(ValueError, match="closed solid"):
            tool(broken, cameras)
        with pytest.raises(ValueError, match="metadata"):
            tool(scene_bytes(bad_color=True), cameras)
        with pytest.raises(ValueError, match="depth"):
            tool(data, [replace(cameras[0], depth=None)])


@pytest.mark.parametrize("tool", ["overlaps", "physics"])
def test_commands(
    tool: str,
    room: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    job = prepare(room, tmp_path / "job", "C")
    perturb_training(job.training)
    monkeypatch.chdir(job.work)
    monkeypatch.setattr(cli, "TRAINING", job.training)
    monkeypatch.setattr(
        sys, "argv", ["room-bench", tool, *(["--fix"] if tool == "overlaps" else [])]
    )
    monkeypatch.setenv("ROOM_ROUTE", "A")
    with pytest.raises(SystemExit):
        cli.main()
    monkeypatch.setenv("ROOM_ROUTE", "C")
    data = scene_bytes()
    Path("room.glb").write_bytes(data)
    assert cli.main() == 0
    output = Path(json.loads(capsys.readouterr().out)["output"])
    assert output.name == tool + ".glb"
    result = output.read_bytes()
    load_glb(result, final=True)
    assert cli.main() == 1
    assert "exists" in json.loads(capsys.readouterr().out)["error"]
    assert output.read_bytes() == result and Path("room.glb").read_bytes() == data
    win, refused = [json.loads(line) for line in Path("tools.jsonl").read_text().splitlines()]
    assert win["tool"] == tool and win["before"] == win["after"]
    assert refused["error"] and refused["before"] == refused["after"]


def test_painted_transform() -> None:
    from test_fit import example

    from room_bench.fit import fit
    from room_bench.paint import paint, unseen

    data, clean, _ = example("crate")
    cameras = noisy(clean, 6100)
    fitted, decision = fit(data, cameras, "target")
    assert decision["kept"]
    baked, _ = paint(fitted, cameras, "target", size=128)
    output, _ = physics(baked, cameras)
    before = load_glb(baked, final=True)
    after = load_glb(output, final=True)
    assert unseen(output, "target") == unseen(baked, "target")
    assert np.array_equal(after.geometry()[1].texture, before.geometry()[1].texture)
    assert np.array_equal(after.meshes["target"].vertices, before.meshes["target"].vertices)
    assert "hull" not in after.meshes
    assert np.allclose(
        after.meshes["target.convex.0"].bounds, before.meshes["target"].bounds, atol=0.0001
    )


def test_named_support_and_residual() -> None:
    # The stand intersects the floor and is fixed, so gravity cannot fix it.
    stand = Box("stand", (0, 0.19, 0), (1, 0.42, 1), 0x336699)
    upper = Box("crate", (0, 0.75, 0), BOX.size, 0xAC6332)
    data, cameras = draft([FLOOR, stand, upper], fixed=("stand",))
    _, report = physics(data, cameras)
    assert report["objects"]["crate"]["supportedBy"] == ["stand"]
    (pair,) = report["overlaps"]
    assert {pair["a"], pair["b"]} == {"stand", "shell"}
    assert pair["mm"] == pytest.approx(20, abs=0.1)


def test_dense_static_shell(monkeypatch: pytest.MonkeyPatch) -> None:
    from room_bench import dynamics
    from room_bench.simulated import textured

    # An L-shaped room must not turn into a single convex obstruction.
    boxes = [
        Box("floor", FLOOR.center, FLOOR.size, FLOOR.color),
        Box("wall", (-2.9, 1, 0), (0.1, 2, 6), 0xAAAAAA),
        Box("wall", (0, 1, -2.9), (6, 2, 0.1), 0xAAAAAA),
    ]
    data, cameras = draft([FLOOR, BOX])
    model = load_glb(data, require_metadata=True)
    model.meshes["shell"] = textured(boxes, divisions=16, tile=32)
    for row in model.rows:
        row.pop("collision")
    original = dynamics.solid

    def check_solid(source: Model, row: dict[str, object], i: int) -> dict[str, object]:
        assert row["class"] != "shell"
        return original(source, row, i)

    monkeypatch.setattr(dynamics, "solid", check_solid)
    data = model.encode(draft=True)
    planted = translate(data, "crate", y=-0.03)
    world = dynamics.World(planted, cameras, probe=True)
    assert world.m.nflex == 1 and world.m.flex_rigid[0]
    assert world.m.nflexelem == 36 * 16**2
    (pair,) = overlaps(planted, cameras)[1]["pairs"]
    assert pair["mm"] == pytest.approx(30, abs=0.1)
    output, report = physics(data, cameras)
    assert report["objects"]["crate"]["supportedBy"] == ["shell"]
    assert report["objects"]["crate"]["stable"]
    assert len(load_glb(output, final=True).meshes["shell"].faces) == 36 * 16**2
