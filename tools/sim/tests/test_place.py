"""A place as the server hands it over: modelled walls, separate objects, scan leftovers."""

import json
from pathlib import Path
from typing import Any

import mujoco
import numpy as np
import pytest
import trimesh
from shapely.geometry import Polygon

from tests.test_scene import ROOM, box, concat, ray
from worldops_sim.place import convert
from worldops_sim.scene import (
    Report,
    SceneObject,
    build_object,
    drop_stray,
    is_closed,
    refine,
    to_mjcf,
)


def y_up(v: Any) -> Any:
    """Undo from_y_up: the frame the server writes."""
    v = np.asarray(v, float)
    return np.stack([v[..., 0], v[..., 2], -v[..., 1]], -1)


def coarse(ext: tuple[float, float, float], at: tuple[float, float, float]) -> trimesh.Trimesh:
    """A modelled box: two big triangles a side."""
    m = trimesh.creation.box(ext)
    m.apply_translation(at)
    return m


def corners(ext: tuple[float, float, float], at: tuple[float, float, float]) -> Any:
    return coarse(ext, at).vertices[:8]


def write(path: Path, objects: list[dict[str, Any]], shell: trimesh.Trimesh | None = None) -> Path:
    arrays: dict[str, Any] = {
        "shell_v": y_up(shell.vertices) if shell else np.zeros((0, 3)),
        "shell_f": shell.faces if shell else np.zeros((0, 3), np.int64),
    }
    listed = []
    for k, o in enumerate(objects):
        mesh = o.pop("mesh", None)
        arrays[f"o{k}_v"] = y_up(mesh.vertices) if mesh else np.zeros((0, 3))
        arrays[f"o{k}_f"] = mesh.faces if mesh else np.zeros((0, 3), np.int64)
        arrays[f"o{k}_b"] = y_up(np.array(o.pop("boxes", np.zeros((0, 8, 3)))))
        listed.append({"class": None, "material": None, "movable": False, "shell": False, **o})
    np.savez(path, objects=json.dumps(listed), **arrays)
    return path


def table() -> trimesh.Trimesh:
    legs = [
        coarse((0.05, 0.05, 0.71), (0.8 + sx * 0.65, -1.4 + sy * 0.4, 0.355))
        for sx in (-1, 1)
        for sy in (-1, 1)
    ]
    return concat([coarse((1.4, 0.9, 0.04), (0.8, -1.4, 0.73)), *legs])


@pytest.fixture(scope="module", params=["boxes", "mesh"])
def modelled(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory
) -> dict[str, Any]:
    names = ["floor", "east", "west", "north", "south", "wall-a", "wall-b", "lintel"]
    objects = []
    for name, (ext, at) in zip(names, ROOM, strict=True):
        solid: dict[str, Any] = {"boxes": [corners(ext, at)]}
        if request.param == "mesh":
            solid["mesh"] = coarse(ext, at)
        objects.append({"id": name, "shell": True, "movable": True, **solid})
    objects.append({"id": "table", "class": "table", "movable": True, "mesh": table()})
    source = write(tmp_path_factory.mktemp("place") / "place.npz", objects)
    manifest: dict[str, Any] = json.loads(convert(source))
    return manifest


def test_modelled_room_is_solid_where_it_was_modelled(modelled: dict[str, Any]) -> None:
    assert modelled["shell"] == []
    by_id = {o["id"]: o for o in modelled["objects"]}
    assert [o["id"] for o in modelled["objects"] if o["movable"]] == ["table"]
    assert all(o["parts"] for o in by_id.values())
    m = mujoco.MjModel.from_xml_string(to_mjcf(modelled))
    d = mujoco.MjData(m)
    mujoco.mj_forward(m, d)
    for z in (0.05, 1.0, 1.9):
        width = ray(m, d, [1.0, 0, z], [-1, 0, 0]) + ray(m, d, [1.0, 0, z], [1, 0, 0])
        assert abs(width - 0.8) < 0.01, (z, width)
    for x in np.linspace(-2.8, 2.8, 15):
        for y in (-2.2, -0.3, 0.3, 2.2):
            assert abs(ray(m, d, [x, y, 0.3], [0, 0, -1]) - 0.3) < 0.003, (x, y)


def test_the_table_stands_still_with_the_space_below_open(modelled: dict[str, Any]) -> None:
    report = modelled["report"]
    assert report["fell_through"] == [] and report["settle_moved_m"]["table"] < 0.01
    assert report["objects"]["table"]["closed"] is True
    assert report["objects"]["table"]["parts"] == 5  # legs and top, exactly as modelled


def test_finished_objects_are_reused(modelled: dict[str, Any], tmp_path: Path) -> None:
    objects = [{"id": o["id"], "built": o} for o in modelled["objects"]]
    again = json.loads(convert(write(tmp_path / "place.npz", objects)))
    assert again["objects"] == modelled["objects"] and again["report"]["objects"] == {}


def test_a_dented_piece_is_split_and_the_plain_ones_kept_exact() -> None:
    seat = coarse((0.5, 0.5, 0.05), (0, 0, 0.45))
    # An upside-down U, one piece: its hull would fill the space between the legs.
    u = trimesh.creation.extrude_polygon(
        Polygon(
            [
                (-0.4, 0),
                (-0.3, 0),
                (-0.3, 0.4),
                (0.3, 0.4),
                (0.3, 0),
                (0.4, 0),
                (0.4, 0.5),
                (-0.4, 0.5),
            ]
        ),
        0.4,
    )
    u.apply_transform(trimesh.transformations.rotation_matrix(np.pi / 2, [1, 0, 0], [0, 0, 0]))
    u.apply_translation((0, 0.2, 0))
    bench = concat([seat, u])
    report = Report()
    out = build_object(SceneObject("bench", bench.vertices, bench.faces), report)
    info = report.objects["bench"]
    assert info["closed"] and info["blocked_under"] <= 0.05 and len(out["parts"]) >= 4, info


def test_a_hidden_wall_is_gone(modelled: dict[str, Any]) -> None:
    m = mujoco.MjModel.from_xml_string(to_mjcf(modelled, hidden={"wall-a"}))
    d = mujoco.MjData(m)
    mujoco.mj_forward(m, d)
    assert ray(m, d, [-1.5, -1.0, 1.0], [0, 1, 0]) > 3


def test_an_unusable_mesh_falls_back_to_the_boxes() -> None:
    crate = corners((0.4, 0.4, 0.4), (0, 0, 0.2))
    flat = SceneObject("a", np.zeros((3, 3)), np.array([[0, 1, 2]]), boxes=[crate])
    report = Report()
    out = build_object(flat, report)
    assert len(out["parts"]) == 1 and out["movable"] and report.objects["a"]["from_boxes"]
    nothing = build_object(SceneObject("b", np.zeros((0, 3)), np.zeros((0, 3), int)), report)
    assert nothing["parts"] == [] and not nothing["movable"]
    # MuJoCo refuses a loose body without a mass, so an object with nothing solid stays fixed.
    mujoco.MjModel.from_xml_string(
        to_mjcf({"shell": [], "objects": [out, nothing]}),
    )


def test_an_open_mesh_is_reported_and_still_solid() -> None:
    crate = box((0.4, 0.4, 0.4), (0, 0, 0.2))
    top = crate.triangles_center[:, 2] < 0.399
    report = Report()
    out = build_object(SceneObject("bin", crate.vertices, crate.faces[top]), report)
    assert report.objects["bin"]["closed"] is False and out["parts"]
    assert is_closed(crate.vertices, crate.faces)


def test_big_triangles_are_split_without_changing_the_surface() -> None:
    m = coarse((6, 0.1, 2.4), (0, 0, 1.2))
    v, f = refine(m.vertices, m.faces)
    size = np.linalg.norm(v[f] - v[np.roll(f, -1, axis=1)], axis=2)
    assert size.max() <= 0.12
    assert trimesh.Trimesh(v, f).area == pytest.approx(m.area)


def test_only_a_tiny_loose_fragment_is_dropped() -> None:
    floor = box((2, 2, 0.02), (0, 0, -0.01))
    speck = coarse((0.05, 0.05, 0.05), (0, 0, 0.5))  # floats: one stray depth reading
    cup = coarse((0.06, 0.06, 0.08), (0.5, 0.5, 0.041))  # stands on the floor
    lamp = coarse((0.2, 0.2, 0.1), (-0.5, 0, 1.5))  # hangs free, but it is a thing
    scene = concat([floor, speck, cup, lamp])
    report = Report()
    kept = drop_stray(np.asarray(scene.vertices), np.asarray(scene.faces), report)
    assert report.stray_faces == len(speck.faces)
    heights = scene.vertices[kept][..., 2].mean(1)
    assert not np.any((heights > 0.4) & (heights < 0.6))
    assert np.any(np.abs(heights - 0.08) < 0.01) and np.any(heights > 1.4)
