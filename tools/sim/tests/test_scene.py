"""The converter on a scan-like room: noisy, holey, walls scanned from both sides."""

from typing import Any

import mujoco
import numpy as np
import pytest
import trimesh

from worldops_sim.scene import Bundle, SceneObject, build_scene, from_y_up, to_mjcf

RNG = np.random.default_rng(3)


def concat(parts: list[trimesh.Trimesh]) -> trimesh.Trimesh:
    out = trimesh.util.concatenate(parts)
    assert isinstance(out, trimesh.Trimesh)
    return out


def scanify(m: trimesh.Trimesh, noise: float, holes: int) -> trimesh.Trimesh:
    """Phone-scan flaws: vertex noise and round holes."""
    v = m.vertices + RNG.normal(0, noise, m.vertices.shape)
    c = v[m.faces].mean(1)
    keep = np.ones(len(m.faces), bool)
    for _ in range(holes):
        p = c[RNG.integers(len(c))]
        keep &= np.linalg.norm(c - p, axis=1) > RNG.uniform(0.05, 0.12)
    return trimesh.Trimesh(v, m.faces[keep], process=False)


def box(
    ext: tuple[float, float, float], at: tuple[float, float, float], edge: float = 0.05
) -> trimesh.Trimesh:
    """A box meshed like a scan: even triangles about `edge` across, not long slivers."""
    parts = []
    for axis in range(3):
        a, b = [k for k in range(3) if k != axis]
        na, nb = (max(1, int(np.ceil(ext[k] / edge))) for k in (a, b))
        ga, gb = np.meshgrid(
            np.linspace(-ext[a] / 2, ext[a] / 2, na + 1),
            np.linspace(-ext[b] / 2, ext[b] / 2, nb + 1),
            indexing="ij",
        )
        idx = np.arange((na + 1) * (nb + 1)).reshape(na + 1, nb + 1)
        q = np.stack([idx[:-1, :-1], idx[1:, :-1], idx[1:, 1:], idx[:-1, 1:]], -1).reshape(-1, 4)
        tri = np.concatenate([q[:, [0, 1, 2]], q[:, [0, 2, 3]]])
        for side in (-1, 1):
            v = np.zeros((ga.size, 3))
            v[:, a], v[:, b], v[:, axis] = ga.ravel(), gb.ravel(), side * ext[axis] / 2
            f = tri if side > 0 else tri[:, ::-1]
            m = trimesh.Trimesh(v, f, process=False)
            if (m.face_normals[0][axis] > 0) != (side > 0):
                m.invert()
            parts.append(m)
    out = concat(parts)
    out.apply_translation(at)
    return out


ROOM = [
    ((6, 5, 0.02), (0, 0, -0.01)),
    ((0.1, 5, 2.4), (3, 0, 1.2)),
    ((0.1, 5, 2.4), (-3, 0, 1.2)),
    ((6, 0.1, 2.4), (0, 2.5, 1.2)),
    ((6, 0.1, 2.4), (0, -2.5, 1.2)),
    ((3.6, 0.1, 2.4), (-1.2, 0, 1.2)),
    ((1.6, 0.1, 2.4), (2.2, 0, 1.2)),
    ((0.8, 0.1, 0.4), (1.0, 0, 2.2)),
]


@pytest.fixture(scope="module")
def room() -> dict[str, Any]:
    # 6 x 5 m room; the wall at y=0 has an 80 cm doorway at x 0.6..1.4.
    parts = [box(e, a) for e, a in ROOM]
    shell = scanify(concat(parts), 0.004, 10)
    table = concat(
        [box((1.4, 0.9, 0.04), (0, 0, 0.73))]
        + [
            box((0.05, 0.05, 0.71), (sx * 0.65, sy * 0.4, 0.355))
            for sx in (-1, 1)
            for sy in (-1, 1)
        ]
    )
    table.apply_translation((0.8, -1.4, 0))
    crate = box((0.4, 0.4, 0.4), (-1.5, 1.2, 0.201))
    objs = [
        SceneObject(
            "table-1", scanify(table, 0.002, 0).vertices, table.faces, movable=True, cls="table"
        ),
        SceneObject("crate-1", crate.vertices, crate.faces, cls="crate"),
    ]
    bundle = build_scene(shell.vertices, shell.faces, objs)
    return {"bundle": bundle, "shell": shell}


def ray(m: mujoco.MjModel, d: mujoco.MjData, p: list[float], v: list[float]) -> float:
    gid = np.zeros(1, np.int32)
    return float(mujoco.mj_ray(m, d, np.array(p, float), np.array(v, float), None, 1, -1, gid))


def model(b: Bundle) -> tuple[mujoco.MjModel, mujoco.MjData]:
    m = mujoco.MjModel.from_xml_string(b.mjcf)
    d = mujoco.MjData(m)
    mujoco.mj_forward(m, d)
    return m, d


def test_planes_merge_into_few_boxes(room: dict[str, Any]) -> None:
    r = room["bundle"].report
    assert r.plane_boxes + r.tiles < 450, (r.plane_boxes, r.tiles)  # 2,700 before merging
    assert r.plane_boxes > 0


def test_doorway_keeps_its_width(room: dict[str, Any]) -> None:
    m, d = model(room["bundle"])
    # From the middle of the doorway at knee height, look along the wall both ways.
    left = ray(m, d, [1.0, 0, 0.5], [-1, 0, 0])
    right = ray(m, d, [1.0, 0, 0.5], [1, 0, 0])
    assert abs(left + right - 0.8) < 0.02, (left, right)


def test_space_under_table_stays_open(room: dict[str, Any]) -> None:
    m, d = model(room["bundle"])
    under = ray(m, d, [-0.5, -1.4, 0.35], [1, 0, 0])  # passes between the legs
    assert under == -1 or under > 1.2, under
    top = ray(m, d, [0.8, -1.4, 1.5], [0, 0, -1])
    assert abs(top - (1.5 - 0.75)) < 0.03, top


def test_floor_has_no_holes(room: dict[str, Any]) -> None:
    m, d = model(room["bundle"])
    xs = np.linspace(-2.8, 2.8, 25)
    ys = np.linspace(-2.3, 2.3, 21)
    misses = [(x, y) for x in xs for y in ys if ray(m, d, [x, y, 0.3], [0, 0, -1]) < 0]
    assert not misses, misses[:5]


def test_objects_rest_and_nothing_falls(room: dict[str, Any]) -> None:
    r = room["bundle"].report
    assert r.ok, (r.overlaps, r.fell_through)
    assert all(v < 0.01 for v in r.settle_moved_m.values()), r.settle_moved_m
    assert r.objects["table-1"]["parts"] >= 5  # legs and top, not one hull
    assert r.objects["table-1"]["mass_kg"] == 20.0


def test_binary_model_and_offsets(room: dict[str, Any]) -> None:
    b = room["bundle"]
    assert len(b.mjb()) > 1000
    xml = to_mjcf(
        b.manifest,
        offsets={"crate-1": [0.5, 0, 0, 0, 0, 0, 1]},
        hidden={"table-1"},
    )
    m = mujoco.MjModel.from_xml_string(xml)
    assert m.body("obj:crate-1").pos[0] == pytest.approx(0.5)
    with pytest.raises(KeyError):
        m.body("obj:table-1")


def test_y_up_conversion() -> None:
    v = from_y_up(np.array([[1.0, 2.0, 3.0]]))
    assert v.tolist() == [[1.0, -3.0, 2.0]]


@pytest.mark.parametrize("seed", [0, 1, 2, 3, 4, 5])
def test_doorway_and_floor_hold_for_any_noise(seed: int) -> None:
    global RNG
    RNG = np.random.default_rng(seed)
    shell = scanify(concat([box(e, a) for e, a in ROOM]), 0.004, 10)
    m, d = model(build_scene(shell.vertices, shell.faces, [], run_check=False))
    # Robot heights: a floor cleaner to a humanoid's head. The top corners of the opening
    # resolve only to the 25 cm grid, so above 1.5 m is not checked.
    for z in (0.05, 0.5, 1.0, 1.5):
        width = ray(m, d, [1.0, 0.02, z], [-1, 0, 0]) + ray(m, d, [1.0, 0.02, z], [1, 0, 0])
        assert abs(width - 0.8) < 0.02, (z, width)
    for x in np.linspace(-2.8, 2.8, 15):
        for y in (-2.2, -1.0, -0.3, 0.3, 1.0, 2.2):
            # no hole, no step a floor cleaner would notice (worst seen: 1.02 cm, a noisy patch)
            assert abs(ray(m, d, [x, y, 0.3], [0, 0, -1]) - 0.3) < 0.02, (x, y)


@pytest.mark.parametrize("foot", [(0.06, 0.06, 0.72), (0.05, 0.6, 0.72), (0.4, 0.5, 0.6)])
@pytest.mark.parametrize("off", [0.0, 0.13])
def test_gap_between_a_desk_foot_and_the_wall(foot: tuple[float, float, float], off: float) -> None:
    global RNG
    RNG = np.random.default_rng(0)
    gap = 0.3
    shell = scanify(
        concat(
            [
                box((4, 4, 0.02), (0, 0, -0.01)),
                box((0.1, 4, 2.4), (2, 0, 1.2)),
                box(foot, (1.95 - gap - foot[0] / 2, off, foot[2] / 2), 0.03),
            ]
        ),
        0.004,
        0,
    )
    m, d = model(build_scene(shell.vertices, shell.faces, [], run_check=False))
    for z in (0.1, 0.3, 0.5):
        middle = [1.95 - gap / 2, off, z]
        found = ray(m, d, middle, [1, 0, 0]) + ray(m, d, middle, [-1, 0, 0])
        assert abs(found - gap) < 0.02, (z, found)
