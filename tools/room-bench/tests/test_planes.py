import io
import json
from pathlib import Path

import numpy as np
import pytest
from measure_planes import SURFACES, face, measure, scene, views
from noisy import noisy
from PIL import Image
from test_solid import box, draft, join

from room_bench import planes
from room_bench.gate import Gate
from room_bench.model import GlbEditor
from room_bench.solid import LIMITS, check


@pytest.mark.parametrize("name", SURFACES)
def test_noisy(name: str) -> None:
    for seed in (6101, 6113):
        cloud = planes.Depth(noisy(views(name), seed))
        for cm in (0, -2, 2, -8, 8, -12, 12):
            result = measure(name, cloud, cm / 100)
            if abs(cm) < 5 or name == "rug":
                assert result.passed, result.problems
            else:
                (issue,) = result.problems
                assert issue["kind"] == "misplaced"
                assert np.dot(issue["vectorMm"], SURFACES[name]) == pytest.approx(-10 * cm, abs=25)
                assert issue["direction"] in issue["text"]
                assert ("wall facing +z" if name == "wall" else name) in issue["text"]


def test_ambiguity() -> None:
    clean = views("wall")
    assert measure("wall", planes.Depth(clean[:2]), 0.1).passed
    assert measure("wall", planes.Depth(clean[:3] + views("wall", shift=0.2)[3:]), 0.1).passed
    for kind in ("glass", "mirror"):
        assert measure("sofa", planes.Depth(views("sofa")), 0.12, {"material": kind}).passed
    for size in [(2.95, 2.55, 0.2), (1.6, 1.6, 0.2), (0.9, 0.8, 0.04)]:
        cabinet = box(y=-size[1] / 2, z=size[2] / 2, size=size)
        cloud = planes.Depth(noisy(views("wall", [cabinet]), 33))
        assert measure("wall", cloud, cabinet=cabinet).passed
        if size[0] < 2:
            assert measure("wall", cloud).passed
    for item in (box(size=(2.96, 0.1, 2.58)), box(size=(1.2, 0.2, 1.4))):
        cloud = planes.Depth(noisy(views("floor", [item]), 6))
        assert measure("floor", cloud, platform=item).passed
    clutter = [box(x, 0, z, (0.35, 0.12, 0.35)) for x in (-0.7, 0, 0.7) for z in (-0.4, 0.4)]
    assert measure(
        "rug", planes.Depth(views("rug", clutter)), 0, {"class": "table"}, items=join(*clutter)
    ).passed
    # The submitted backing is completely hidden.
    assert measure("sofa", planes.Depth(views("sofa")), 0.1, cover=scene("sofa", 0.25)).passed


def test_training_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    training = tmp_path / "training"
    private = tmp_path / "judge"
    training.mkdir()
    private.mkdir()
    rows = []
    for i, f in enumerate(views("wall") + views("floor")):
        row = {
            "id": str(i),
            "image": f"{i}.jpg",
            "depth": f"{i}.raw",
            "pose": f.pose,
            "depthWidth": 80,
            "depthHeight": 60,
            "fx": 92.16,
            "fy": 92.16,
            "cx": 64,
            "cy": 36,
        }
        Image.fromarray(f.image).save(training / row["image"])
        (training / row["depth"]).write_bytes(f.depth.tobytes())
        rows.append(row)
    rows.extend(
        [
            dict(rows[0], id="bad", depth="missing"),
            dict(rows[0], id="escape", depth="../judge/0.raw"),
        ]
    )
    (training / "room.json").write_text(json.dumps({"frames": rows}))
    opened = []
    forbidden = []
    original = io.open

    def guarded(path: Path, *args: object, **kwargs: object) -> object:
        if isinstance(path, Path):
            if path.resolve().is_relative_to(private):
                forbidden.append(path)
            if path.is_relative_to(training):
                opened.append(path)
        return original(path, *args, **kwargs)  # type: ignore[call-overload]

    monkeypatch.setattr(io, "open", guarded)
    gate = Gate(tmp_path, tmp_path / "cache", private / "sock", training)
    count = len(opened)
    assert count > 12
    data = draft(shell=join(face("wall", 0.1), face("floor", 0.1)))
    for command in (b"S", b"P"):
        reply = gate.evaluate(command, data)[0]
        assert {p["surface"] for p in reply["problems"]} == {"wall facing +z", "floor"}
    edit = GlbEditor(data)
    node = next(n for n in edit.doc["nodes"] if "extras" in n)
    node["extras"]["scanReason"] = {"floor": "Raised finish"}
    reply, _, entry = gate.evaluate(b"P", edit.encode())
    assert entry and entry["scanReasons"] == reply["scanReasons"] == {
        "shell": {"floor": "Raised finish"}
    }
    assert [p["surface"] for p in reply["problems"]] == ["wall facing +z"]
    assert len(opened) == count and not forbidden
    for reason in ("entire shell", {"floor": " "}, {"ceiling": "x" * (LIMITS.reasons + 1)}):
        node["extras"]["scanReason"] = reason
        assert any(p["kind"] == "reason" for p in check(edit.encode(), tmp_path).problems)


def test_keep_and_settle(tmp_path: Path) -> None:
    mesh = face("sofa", 0.1)
    floor = box(y=-0.535, size=(5, 0.1, 5))
    data = draft(shell=floor, sofa=mesh)
    cloud = planes.Depth(views("sofa"))
    result = check(data, tmp_path, depth=cloud, settle=True)
    assert not result.moves and any(p["kind"] == "misplaced" for p in result.problems)
    edit = GlbEditor(data)
    node = next(n for n in edit.doc["nodes"] if n.get("name") == "sofa")
    node["extras"]["scanReason"] = "Moved since capture"
    kept = check(edit.encode(), tmp_path, depth=cloud)
    assert kept.scanReasons == {"sofa": "Moved since capture"}
    assert not any(p["kind"] == "misplaced" for p in kept.problems)
    node["extras"]["scanReason"] = ""
    assert any(p["kind"] == "reason" for p in check(edit.encode(), tmp_path).problems)


def test_no_independent_views() -> None:
    same = views("wall")[0]
    assert measure("wall", planes.Depth([same] * 6), 0.1).passed


def test_foreground_on_sofa() -> None:
    cushion = box(y=-0.42, z=0.07, size=(1.9, 0.84, 0.14))
    cloud = planes.Depth(noisy(views("sofa", [cushion]), 77))
    assert measure("sofa", cloud, cushion=cushion).passed


def test_wall_with_narrow_visible_margin() -> None:
    # A tall missing panel covers almost everything, with a strip of real wall beside it.
    panel = box(x=-0.11, y=-1.3, z=0.09, size=(2.78, 2.6, 0.18))
    assert measure("wall", planes.Depth(noisy(views("wall", [panel]), 4))).passed


def test_occluded_by_submitted_panel() -> None:
    # The returns are in front of the panel. The wall behind it is unseen.
    cover = box(y=-1.45, z=-0.1, size=(3.4, 2.9, 0.03))
    result = measure("wall", planes.Depth(views("wall")), -0.2, cover=cover)
    assert all("shell" not in p["objects"] for p in result.problems)


def test_room_interior() -> None:
    shell = box(y=-1.3, z=1.9, size=(3, 2.6, 4))
    result = measure("wall", planes.Depth(views("wall")), -0.1, shell=shell)
    assert [p["surface"] for p in result.problems] == ["wall facing +z"]


@pytest.mark.parametrize("cm", [-12, -8, -2, 0, 2, 8, 12])
def test_rug_with_floor(tmp_path: Path, cm: int) -> None:
    data = draft(shell=face("floor", -0.012), rug=face("rug", cm / 100))
    result = check(data, tmp_path, depth=planes.Depth(noisy(views("rug"), 6100)))
    assert [p["kind"] for p in result.problems] == (
        ["floating" if cm > 0 else "overlap"] if cm else []
    )


def test_furnished_majority() -> None:
    from measure_planes import furnished, furnished_views

    caught = floors = 0
    for seed in range(6):
        cloud = furnished_views(60, seed)
        assert not furnished(cloud, False).problems
        result = furnished(cloud, False, "w-x", -12)
        caught += any(p["surface"] == "wall facing +x" for p in result.problems)
        floors += any(p["surface"] == "floor" for p in furnished(cloud, True, "floor", 8).problems)
    assert caught >= 4
    assert floors >= 4


@pytest.mark.parametrize(
    "name,material",
    [("wall", "plaster, oak floor, glass windows"), ("sofa", "fiberglass"), ("wall", "mirror")],
)
def test_no_blanket_exemption(name: str, material: str) -> None:
    result = measure(name, planes.Depth(views(name)), -0.1, {"material": material})
    assert not result.passed and "add the object" in result.problems[0]["text"]


def multi_primitive_shell() -> GlbEditor:
    edit = GlbEditor(draft(shell=join(face("wall", 0.1), face("floor", 0.1))))
    node = next(n for n in edit.doc["nodes"] if "mesh" in n)
    node["extras"]["material"] = "plaster, glass windows"
    mesh = edit.doc["meshes"][node["mesh"]]
    original = mesh["primitives"][0]
    edit.doc["materials"] = [{"name": "Window glass"}, {"name": "Plaster"}]
    triangles = join(face("wall", 0.1), face("floor", 0.1)).faces
    mesh["primitives"] = [
        dict(original, material=i, indices=edit.accessor(f.ravel(), "SCALAR"))
        for i, f in enumerate(np.split(triangles, 2))
    ]
    return edit


def test_material_by_surface(tmp_path: Path) -> None:
    from room_bench.model import load_glb

    edit = multi_primitive_shell()
    node = next(n for n in edit.doc["nodes"] if "mesh" in n)
    cloud = planes.Depth(views("wall") + views("floor"))
    result = check(edit.encode(), tmp_path, depth=cloud)
    assert [p["surface"] for p in result.problems] == ["floor"], result.problems
    assert [p["surface"] for p in result.warnings] == ["wall facing +z"]
    node["extras"]["scanReason"] = {"floor": "Raised floor"}
    gate = Gate(tmp_path, tmp_path / "cache", tmp_path / "unused")
    gate.depth = cloud
    reply, _, row = gate.evaluate(b"P", edit.encode())
    assert row and row["kept"] and reply["warnings"] == row["warnings"] == result.warnings
    assert (
        len(load_glb((tmp_path / row["file"]).read_bytes(), final=True, solid=True).geometry()) == 2
    )


@pytest.mark.parametrize("why", ["glass", "mirror", "conflict", "few", "sparse"])
def test_placement_warning(why: str) -> None:
    name = "sofa"
    clean = views(name)
    extra = {}
    if why == "conflict":
        clean = clean[:3] + views(name, shift=0.2)[3:]
    elif why == "few":
        clean = clean[:2]
    elif why == "sparse":
        for frame in clean:
            frame.depth[:, :40] = 0
    else:
        extra = {"material": why}
    result = measure(name, planes.Depth(clean), 0.1, extra)
    assert result.passed
    (warning,) = result.warnings
    assert warning["kind"] == "placement" and warning["objects"] == [name]
    assert warning["mm"] == pytest.approx(100, abs=5)
    assert why in warning["text"].lower()
    assert not measure(name, planes.Depth(views(name)), 0, extra).warnings
    assert not measure(name, planes.Depth([]), 0.1, extra).warnings


def test_one_dissent() -> None:
    clean = views("wall")
    result = measure("wall", planes.Depth(clean[:5] + views("wall", shift=0.2)[5:]), 0.1)
    assert not result.passed and result.problems[0]["views"] == 5


def test_foreground_advice() -> None:
    result = measure("wall", planes.Depth(views("wall")), -0.1)
    assert "add the object" in result.problems[0]["text"]


def test_explained_noise_tail() -> None:
    # The thin finish and its backing are indistinguishable. A few noisy
    # returns beyond the floor's uncertainty band cannot identify the rug.
    frames = views("rug")
    for seed in range(6100, 6120):
        result = measure("rug", planes.Depth(noisy(frames, seed)), 0.12)
        assert result.passed, (seed, result.problems)


def test_thin_views() -> None:
    frames = views("wall")
    for f in frames:
        f.depth[:27, :] = 0
        f.depth[30:, :] = 0
    # Leave a narrow band with enough neighbours to estimate normals.
    assert not measure("wall", planes.Depth(frames), 0.1).warnings
    frames = views("wall")
    for f in frames:
        f.depth[:27, :] = 0
        f.depth[32:, :] = 0
        f.depth[:, :32] = 0
        f.depth[:, 48:] = 0
    result = measure("wall", planes.Depth(frames), 0.1)
    assert result.passed and len(result.warnings) == 1
