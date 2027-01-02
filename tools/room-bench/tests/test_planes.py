import io
import json
from pathlib import Path

import numpy as np
import pytest
from measure_planes import SURFACES, face, measure, scene, tiles, views
from noisy import noisy
from PIL import Image
from test_solid import Mesh, box, draft, join

from room_bench import planes
from room_bench.gate import Gate
from room_bench.model import GlbEditor
from room_bench.solid import LIMITS, Result, check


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


def stage_views(training: Path, names: list[str]) -> None:
    training.mkdir()
    rows = []
    for i, f in enumerate([f for name in names for f in views(name)]):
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


def test_training_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    training = tmp_path / "training"
    private = tmp_path / "judge"
    stage_views(training, ["wall", "floor"])
    (training / "scan.glb").write_bytes(draft(shell=face("floor")))
    private.mkdir()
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
    assert opened.count(training / "scan.glb") == 1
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


@pytest.mark.parametrize("name", ["wall", "ceiling", "floor"])
def test_tiles(name: str) -> None:
    cloud = planes.Depth(noisy(views(name), 6101))
    for cm in (0, -2, 2, -8, 8, -12, 12):
        panel = tiles(face(name, cm / 100), pitch=0.16)
        result = measure(name, cloud, shell=panel)
        assert result.passed == (abs(cm) <= 2), (cm, result.problems)
        if not result.passed:
            (issue,) = result.problems
            assert issue["kind"] == "misplaced" and "centre" not in issue["text"]
            assert np.dot(issue["vectorMm"], SURFACES[name]) == pytest.approx(-10 * cm, abs=25)


def patch(name: str, x: float, y: float, w: float, h: float, offset: float) -> Mesh:
    panel = face(name)
    n = np.array(SURFACES[name])
    v = np.array([0, 0, 1]) if n[1] else np.array([0, 1, 0])
    panel.vertices *= np.array([w / 3, h / 2.6, h / 2.6])
    panel.apply_translation(n * offset + x * np.array([1, 0, 0]) + y * v)
    return panel


def raised(name: str, tiled: bool, offset: float) -> Mesh:
    strips = [patch(name, x, 0, 1, 2.6, 0) for x in (-1, 1)]
    strips.extend(patch(name, 0, y, 1, 0.8, 0) for y in (-0.9, 0.9))
    pieces = [*strips, patch(name, 0, 0, 1, 1, offset)]
    return join(*(tiles(p, pitch=0.28) if tiled else p for p in pieces))


@pytest.mark.parametrize("name", ["floor", "wall"])
@pytest.mark.parametrize("kind", ["tiles", "panel", "lowered", "depth"])
def test_part(name: str, kind: str) -> None:
    shift = -0.1 if kind == "lowered" else 0.1
    panel = (
        tiles(face(name), pitch=0.25)
        if kind == "depth"
        else raised(name, kind in ("tiles", "lowered"), shift)
    )
    if kind == "depth":
        # A recessed square visible through a hole in the surrounding return.
        recess = views(name, shift=-0.1)
        frames = views(name)
        for a, b in zip(frames, recess, strict=True):
            points = a.points()
            valid = a.depth > 0
            use = valid.copy()
            use[valid] = (np.abs(points) < 0.5).all(1)
            a.depth[use] = b.depth[use]
    else:
        frames = views(name)
    result = measure(name, planes.Depth(noisy(frames, 6101)), shell=panel)
    assert len(result.problems) == 1 and not result.warnings, result
    issue = result.problems[0]
    assert issue["surface"] == ("floor" if name == "floor" else "wall facing +z")
    assert "centre" in issue["text"] and "size" in issue["text"] and "XYZ" in issue["text"]
    assert issue["mm"] == pytest.approx(100, abs=15)
    n = np.array(SURFACES[name])
    assert issue["centreM"] == pytest.approx(n * (0 if kind == "depth" else shift), abs=0.05)
    assert issue["sizeM"] == pytest.approx(1 - n, abs=0.25)


def test_dense_seams() -> None:
    wall = tiles(face("wall", 0.10), pitch=0.08)
    assert len(wall.faces) > 2000
    (joined,) = planes._faces("shell", wall, LIMITS)
    assert joined.area == pytest.approx(wall.area)
    (issue,) = measure("wall", planes.Depth(views("wall")), shell=wall).problems
    assert issue["surface"] == "wall facing +z"


def test_no_chain() -> None:
    from scipy.spatial.transform import Rotation

    for shape in ("steps", "curve", "apart", "slab", "labels"):
        pieces = []
        for i in range(12 if shape in ("steps", "curve") else 2):
            m = patch("wall", 0, 0, 0.21 if shape in ("steps", "curve") else 0.55, 0.6, 0)
            if shape == "slab":
                if i:
                    m.invert()
                m.apply_translation([0, 0, 0.1 + i * 0.003])
            elif shape == "curve":
                a = np.deg2rad(1.5 * i)
                m.vertices = m.vertices @ Rotation.from_rotvec([0, a, 0]).as_matrix().T + [
                    8 * np.sin(a),
                    0,
                    8 * (np.cos(a) - 1),
                ]
            else:
                x = {"steps": 0.212, "apart": 0.61, "labels": 0.553}[shape]
                m.apply_translation([x * i, 0, 0.1 + (0.006 * i if shape == "steps" else 0)])
            pieces.append(m)
        labels = np.repeat(["mirror", "glass"], 2) if shape == "labels" else None
        surfaces = list(planes._faces("shell", join(*pieces), LIMITS, labels))
        assert surfaces and all(s.area < LIMITS.plane_area for s in surfaces), shape


def test_tile_hole(tmp_path: Path) -> None:
    ring = tiles(face("wall", 0.1), 0.25)
    ring.update_faces((np.abs(ring.triangles_center[:, :2]) > [1, 0.85]).any(1))
    surfaces = list(planes._faces("shell", ring, LIMITS))
    assert len(surfaces) == 1
    wall = surfaces[0]
    assert wall.contains(wall.uv(np.array([[0, 0, 0.1], [1.35, 0.1, 0.1]]))).tolist() == [
        False,
        True,
    ]
    assert not measure("wall", planes.Depth(views("wall")), shell=ring).passed
    # A scan of the frame covers the actual footprint despite the large
    # opening. A scan patch covering only the opening supplies no support.
    cloud = planes.Depth(views("wall"))
    for scan, supported in ((ring, True), (patch("wall", 0, 0, 1.5, 1.2, 0.1), False)):
        (tmp_path / "scan.glb").write_bytes(draft(shell=scan))
        cloud.scan = planes.Scan.load(tmp_path)
        assert measure("wall", cloud, shell=ring).passed == supported
    cloud.scan = None
    cover = ring.copy().apply_translation([0, 0, 0.1])
    behind = patch("wall", 0, 0, 1.3, 1.3, 0.1)
    result = measure("wall", cloud, shell=behind, cover=cover)
    assert any(p["objects"] == ["shell"] for p in result.problems)


def test_scan(tmp_path: Path) -> None:
    training = tmp_path / "training"
    stage_views(training, ["wall"])
    path = training / "scan.glb"
    absent = planes.Depth.load(training)
    expected = measure("wall", absent, 0.1)
    assert not expected.passed
    backwards = face("wall", 0.1)
    backwards.invert()
    scrap = patch("wall", 0, 0, 0.55, 0.55, 0.1)
    for data in (
        b"not a scan",
        draft(shell=face("wall")),
        draft(shell=backwards),
        draft(shell=join(*[scrap] * 30)),
    ):
        path.write_bytes(data)
        result = measure("wall", planes.Depth.load(training), 0.1)
        assert result.problems == expected.problems and not result.warnings
    path.write_bytes(draft(shell=join(face("wall"), face("wall", 0.11))))
    cloud = planes.Depth.load(training)
    fitting = measure("wall", cloud)
    assert fitting.passed and not fitting.warnings
    assert not measure("wall", cloud, -0.1).passed
    warning = measure("wall", cloud, 0.1)
    assert warning.passed
    (w,) = warning.warnings
    assert w["kind"] == "placement" and "scan and depth disagree" in w["text"]
    assert w["mm"] == pytest.approx(100, abs=2) and w["scanMm"] == pytest.approx(10, abs=0.1)
    assert w["text"].count("mm") == 2


def test_scan_part(tmp_path: Path) -> None:
    training = tmp_path / "training"
    stage_views(training, ["floor"])
    panel = raised("floor", True, 0.1)
    path = training / "scan.glb"
    path.write_bytes(draft(shell=patch("floor", 0, 0, 1, 1, 0.1)))
    result = measure("floor", planes.Depth.load(training), shell=panel)
    assert (
        result.passed
        and len(result.warnings) == 1
        and "scan and depth disagree" in result.warnings[0]["text"]
    )
    path.write_bytes(draft(shell=patch("floor", 0, 0, 0.4, 1, 0.1)))
    cloud = planes.Depth.load(training)
    assert not measure("floor", cloud, shell=panel).passed
    edit = GlbEditor(draft(shell=panel))
    next(n for n in edit.doc["nodes"] if "mesh" in n)["extras"]["scanReason"] = {
        "floor": "platform"
    }
    assert check(edit.encode(), tmp_path, depth=cloud).passed


@pytest.mark.parametrize("name", ["floor", "wall"])
def test_raised_panel_over_backing(name: str) -> None:
    # Some meshes keep the hidden triangles under a raised panel.
    panel = join(face(name), patch(name, 0, 0, 1, 1, 0.10))
    result = measure(name, planes.Depth(noisy(views(name), 6113)), shell=panel)
    (issue,) = result.problems
    assert "centre" in issue["text"] and issue["surface"] == (
        "floor" if name == "floor" else "wall facing +z"
    )


def test_furnished_tiles() -> None:
    from measure_planes import furnished, furnished_views

    for n in (12, 60):
        depth = furnished_views(n, 2)
        for cm in (-2, 0, 2):
            assert furnished(depth, False, "w-z", cm, tiled=True).passed
    assert not furnished(depth, False, "w-z", 12, tiled=True).passed
    drift = furnished_views(60, 2, True)
    # In addition to the 35 mm loop drift, each endpoint has 10 mm pose error.
    assert 0.015 <= np.linalg.norm(drift.eyes[0] - drift.eyes[-1]) <= 0.055
    for tiled in (False, True):
        furnished(drift, True, "w-z", 2, tiled=tiled)


def test_scan_fraction(tmp_path: Path) -> None:
    training = tmp_path / "training"
    stage_views(training, ["wall"])
    for fraction, offset, support in (
        (0.55, 0.10, False),
        (0.8, 0.10, True),
        (1, 0.124, True),
        (1, 0.126, False),
    ):
        (training / "scan.glb").write_bytes(
            draft(shell=patch("wall", 0, 0, 3 * fraction, 2.6, offset))
        )
        result = measure("wall", planes.Depth.load(training), 0.1)
        assert result.passed == support and bool(result.warnings) == support


def test_scan_preserves_other_findings(tmp_path: Path) -> None:
    training = tmp_path / "training"
    stage_views(training, ["wall", "floor"])
    submitted = join(face("wall", 0.10), face("floor", 0.10))
    before = measure("wall", planes.Depth.load(training), shell=submitted)
    (training / "scan.glb").write_bytes(draft(shell=join(face("wall", 0.10), face("floor", 0))))
    cloud = planes.Depth.load(training)
    after = measure("wall", cloud, shell=submitted)
    assert after.problems == [p for p in before.problems if p["surface"] == "floor"]
    (warning,) = after.warnings
    assert warning["surface"] == "wall facing +z"
    cloud = planes.Depth(views("wall")[:2])
    weak = measure("wall", cloud, 0.10)
    cloud.scan = planes.Scan.load(training)
    assert measure("wall", cloud, 0.10).warnings == weak.warnings


def uneven_tiles(name: str, kind: str, pitch: float = 0.46) -> Mesh:
    panel = tiles(face(name), pitch=pitch, uneven=False)
    xyz = panel.vertices.reshape(-1, 4, 3)
    if kind == "odd":
        delta = np.zeros(len(xyz))
        delta[[9, -10]] = [0.009, -0.009]
    elif kind == "random":
        delta = np.random.default_rng(6101).uniform(-0.008, 0.008, len(xyz))
    else:
        x = xyz[:, :, 0].mean(1)
        delta = 0.015 * (x / x.max()) ** 2
    xyz += delta[:, None, None] * np.array(SURFACES[name])
    return panel


@pytest.mark.parametrize("name", ["wall", "floor", "ceiling"])
@pytest.mark.parametrize("kind", ["odd", "random", "bow"])
def test_uneven_tiles(name: str, kind: str) -> None:
    cloud = planes.Depth(noisy(views(name), 6101))
    panel = uneven_tiles(name, kind)
    n = np.array(SURFACES[name])
    for cm in (0, -2, 2, -8, 8, -12, 12):
        model = panel.copy().apply_translation(n * (cm / 100))
        result = measure(name, cloud, shell=model)
        if abs(cm) <= 2:
            assert result.passed, result.problems
        else:
            (issue,) = result.problems
            assert np.dot(issue["vectorMm"], n) == pytest.approx(-10 * cm, abs=25)
        shuffled = Mesh(
            model.vertices, np.random.default_rng(321).permutation(model.faces), process=False
        )
        again = measure(name, cloud, shell=shuffled)
        assert (again.problems, again.warnings) == (result.problems, result.warnings)


def test_uneven_cabinet() -> None:
    panel = uneven_tiles("wall", "random").apply_translation([0, 0, 0.10])
    result = Result(b"")
    planes.compare(
        result,
        planes.Depth(views("wall")),
        {"cabinet": panel},
        {"cabinet": {"class": "cabinet", "material": "wood"}},
        "shell",
        LIMITS,
    )
    (issue,) = result.problems
    assert issue["surface"] == "cabinet" and issue["mm"] == pytest.approx(100, abs=10)


def test_odd_tile_footprint() -> None:
    panel = uneven_tiles("wall", "odd")
    surfaces = sorted(planes._faces("shell", panel, LIMITS), key=lambda f: -f.area)
    assert len(surfaces) == 2
    assert surfaces[0].area == pytest.approx(panel.area * 41 / 42)
    centres = panel.vertices.reshape(-1, 4, 3).mean(1)
    covered = np.array([s.contains(s.uv(centres)) for s in surfaces])
    assert covered.sum(1).tolist() == [41, 1]
    assert (covered.sum(0) == 1).all()
    # The omitted tile still blocks a sightline through the hole.
    behind = next(planes._faces("other", face("wall", -0.1), LIMITS))
    blocked, _ = planes._explained(
        behind,
        surfaces,
        centres - [0, 0, 0.1],
        centres + [0, 0, 2],
        np.full(len(centres), 0.02),
        LIMITS,
    )
    assert blocked.all()


def test_many_uneven_tiles() -> None:
    panel = uneven_tiles("wall", "random", 0.06).apply_translation([0, 0, 0.12])
    assert len(panel.faces) > 4000
    (issue,) = measure("wall", planes.Depth(views("wall")), shell=panel).problems
    assert issue["mm"] == pytest.approx(120, abs=10)


@pytest.mark.parametrize("curve", [False, True])
def test_fitting_chain(curve: bool) -> None:
    from scipy.spatial.transform import Rotation

    pieces = []
    frames = views("wall")
    for i in np.arange(12) - 5.5:
        m = patch("wall", 0, 0, 0.21, 2.6, 0)
        if curve:
            a = np.deg2rad(i * 1.5)
            m.vertices = m.vertices @ Rotation.from_rotvec([0, a, 0]).as_matrix().T + [
                8 * np.sin(a),
                0,
                8 * (np.cos(a) - 1),
            ]
        else:
            m.apply_translation([0.212 * i, 0, 0.006 * i])
        pieces.append(m)
    # Intersect the simulated camera rays with the finite strips.
    for frame in frames:
        eye = np.array(frame.pose[:3])
        rays = frame.points() - eye
        t = np.full(len(rays), np.inf)
        for piece in pieces:
            n = piece.face_normals[0]
            k = (piece.vertices[0] - eye) @ n / (rays @ n)
            x = eye[0] + rays[:, 0] * k
            lo, hi = piece.bounds[:, 0]
            t = np.minimum(t, np.where((x >= lo) & (x <= hi), k, np.inf))
        frame.depth[frame.depth > 0] = frame.depth[frame.depth > 0] * np.where(np.isfinite(t), t, 0)
    model = join(*pieces)
    surfaces = list(planes._faces("shell", model, LIMITS))
    assert 1 < len(surfaces) < len(pieces)
    for s in surfaces:
        assert s.area < 4 * pieces[0].area
    assert measure("wall", planes.Depth(noisy(frames, 6113)), shell=model).passed


def test_distinct_shifts() -> None:
    panel = tiles(face("wall"), uneven=False)
    xyz = panel.vertices.reshape(-1, 4, 3)
    xyz[:, :, 2] += 0.009 * np.sign(xyz[:, :, 0].mean(1).round(4))[:, None]
    cloud = planes.Depth(views("wall"))
    cloud.points[:, 2] = np.where(cloud.points[:, 0] < -0.21, 0.10, -0.10)
    result = measure("wall", cloud, shell=panel)
    assert sorted(np.sign(p["vectorMm"][2]) for p in result.problems) == [-1, 1]
    assert all("centreM" in p for p in result.problems)
