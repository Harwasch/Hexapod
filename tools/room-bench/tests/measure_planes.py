"""PYTHONPATH=. .venv/bin/python tests/measure_planes.py"""

import argparse
import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from pathlib import Path
from time import perf_counter

import numpy as np
import trimesh
from agent.geometry import Frame
from numpy.typing import NDArray

from room_bench import planes
from room_bench.model import Row
from room_bench.solid import LIMITS, Result

sys.path.append(str(Path(__file__).resolve().parents[2] / "live"))
from noisy import noisy
from sim.room import Box, look, render

Mesh = trimesh.Trimesh
SURFACES = {
    "floor": (0, 1, 0),
    "ceiling": (0, -1, 0),
    "wall": (0, 0, 1),
    "rug": (0, 1, 0),
    "sofa": (0, 0, 1),
}


def scene(name: str, shift: float = 0) -> Mesh:
    n = np.array(SURFACES[name])
    size = {"rug": [2, 0.012, 1.5], "sofa": [2, 0.85, 0.8]}.get(
        name, [3, 0.1, 2.6] if n[1] else [3, 2.6, 0.1]
    )
    mesh: Mesh = trimesh.creation.box(extents=size)
    mesh.apply_translation(n * (shift - abs(n @ size) / 2))
    return mesh


def face(name: str, shift: float = 0) -> Mesh:
    mesh = scene(name, shift)
    if name in ("wall", "floor", "ceiling"):
        mesh.update_faces(mesh.face_normals @ SURFACES[name] > 0.99)
        mesh.remove_unreferenced_vertices()
    return mesh


def tiles(panel: Mesh, pitch: float = 0.46, *, gap: float = 0.004, uneven: bool = True) -> Mesh:
    """Subdivide a simulated axis-aligned face, leaving independent edges."""
    n = panel.face_normals[0]
    u, v = np.eye(3)[abs(n) < 0.5]
    if np.cross(u, v) @ n < 0:
        u, v = v, u
    basis = np.array([u, v])
    size = basis @ panel.extents
    counts = np.ceil(size / pitch).astype(int)
    grid = np.indices(counts).reshape(2, -1).T
    corners = np.array([[0, 0], [1, 0], [1, 1], [0, 1]])
    xy = (grid[:, None, :] + corners) * size / counts + (0.5 - corners) * gap
    xyz = panel.bounds[0] + xy @ basis
    if uneven:
        # Alternating 2 mm steps and a 1 mm rise across each tile.
        xyz += (
            ((grid.sum(1) % 2 * 2 - 1)[:, None, None])
            * (0.001 + 0.001 * (corners[:, 0:1] - 0.5))
            * n
        )
    faces = np.arange(len(grid))[:, None, None] * 4 + np.array([[0, 1, 2], [2, 3, 0]])
    return Mesh(xyz.reshape(-1, 3), faces.reshape(-1, 3), process=False)


def views(name: str, extra: list[Mesh] | None = None, shift: float = 0) -> list[Frame]:
    n = np.array(SURFACES[name])
    frames = []
    boxes = [
        Box(name if not i else "item", tuple(m.bounds.mean(0)), tuple(m.extents), 0xC88A67)
        for i, m in enumerate([scene(name, shift), *(extra or [])])
    ]
    if name == "rug":
        boxes.append(Box("floor", (0.0, -0.062, 0.0), (5.0, 0.1, 5.0), 0xC88A67))
    k = (92.16, 92.16, 64.0, 36.0)
    for i, x in enumerate([-0.85, -0.32, 0.25, 0.8, 0.5, -0.5]):
        eye = n * (2.3 + 0.15 * (i % 3)) + [
            x,
            0.45 if not n[1] else 0,
            0.6 * (-1) ** i if n[1] else 0,
        ]
        pose = look(tuple(eye.tolist()), (0.0, 0.0, 0.0))
        rgb, depth = render(boxes, pose, 72, intrinsics=k)
        frames.append(Frame(str(i), pose, k, rgb, depth, simulated=True))
    return frames


def measure(
    name: str, cloud: planes.Depth, shift: float = 0, extras: Row | None = None, **others: Mesh
) -> Result:
    key = "shell" if name in ("wall", "floor", "ceiling") else name
    meshes = {key: face(name, shift), **others}
    if name == "rug":
        meshes["shell"] = face("floor", -0.012)
    meta = {obj: {"class": obj, "material": "wood"} for obj in meshes}
    meta[key].update(extras or {})
    result = Result(b"")
    planes.compare(result, cloud, meshes, meta, "shell", LIMITS)
    return result


def item(n: str, c: tuple[float, float, float], s: tuple[float, float, float]) -> Box:
    return Box(n, c, s, 0xC88A67)


# 5 x 4 x 2.6 room, floor top at y=0
SHELL = [
    item("floor", (0, -0.05, 0), (5.2, 0.1, 4.2)),
    item("ceiling", (0, 2.65, 0), (5.2, 0.1, 4.2)),
    item("w-x", (-2.55, 1.3, 0), (0.1, 2.6, 4.2)),
    item("w+x", (2.55, 1.3, 0), (0.1, 2.6, 4.2)),
    item("w-z", (0, 1.3, -2.05), (5.2, 2.6, 0.1)),
    item("w+z", (0, 1.3, 2.05), (5.2, 2.6, 0.1)),
]
FURNITURE = [
    item("sofa", (-1.2, 0.4, -1.5), (2, 0.8, 0.9)),
    item("table", (0.8, 0.72, 0.3), (1.4, 0.05, 0.8)),
    item("cab", (2.3, 0.9, -0.8), (0.4, 1.8, 1.2)),
    item("rug", (0, 0.006, 0), (2.4, 0.012, 1.8)),
    item("bed", (-1.5, 0.25, 1.1), (2, 0.5, 1.5)),
]

CLUTTER = [
    item("c", (0.5, 0.80, 0.2), (0.2, 0.1, 0.2)),
    item("c", (1.1, 0.83, 0.4), (0.15, 0.16, 0.15)),
    item("c", (-1.5, 0.86, -1.5), (0.4, 0.12, 0.4)),
    item("c", (0.6, 0.1, -1.2), (0.3, 0.2, 0.3)),
    item("c", (-0.3, 0.05, 0.3), (0.3, 0.08, 0.2)),
    item("c", (-2.45, 1.4, 0), (0.06, 0.5, 0.7)),
    item("c", (0.5, 1.5, -1.96), (0.8, 0.6, 0.06)),
    item("c", (-1.5, 0.55, 1.3), (0.6, 0.1, 0.5)),
]
MOVES = {
    "floor": (0, 1, 0),
    "ceiling": (0, -1, 0),
    "w-x": (1, 0, 0),
    "w+x": (-1, 0, 0),
    "w-z": (0, 0, 1),
    "w+z": (0, 0, -1),
    "rug": (0, 1, 0),
    "table": (0, 1, 0),
    "sofa": (0, 0, 1),
    "cab": (-1, 0, 0),
    "bed": (0, 1, 0),
}

LABELS = {
    "w-x": "wall facing +x",
    "w+x": "wall facing -x",
    "w-z": "wall facing +z",
    "w+z": "wall facing -z",
}
SHIFTS = (0, -2, 2, -8, 8, -12, 12)
# Split the long sweeps by clutter. Each batch uses all 20 seeds.
BATCHES = (
    "isolated",
    "tiled-isolated",
    "12",
    "tiled-12",
    "missing",
    *(
        prefix + "60-" + clutter
        for prefix in ("", "tiled-", "drift-", "drift-tiled-")
        for clutter in ("modelled", "omitted")
    ),
)
Counts = NDArray[np.int64]


def furnished_views(n: int, seed: int, drift: bool = False) -> planes.Depth:
    rng = np.random.default_rng(seed)
    frames = []
    k = (92.16, 92.16, 64.0, 36.0)
    for i in range(n):
        eye = np.array([rng.uniform(-1.9, 1.7), rng.uniform(1.2, 1.7), rng.uniform(-0.8, 1.6)])
        a = rng.uniform(0, 2 * np.pi)
        p = rng.uniform(-0.7, 0.5)
        target = eye + [np.cos(a) * np.cos(p), np.sin(p), np.sin(a) * np.cos(p)]
        pose = look(tuple(eye), tuple(target))
        rgb, depth = render(SHELL + FURNITURE + CLUTTER, pose, 72, intrinsics=k)
        frames.append(Frame(str(i), pose, k, rgb, depth, simulated=True))
    if drift:
        # Close the trajectory at the first pose. Add a linear 35 mm
        # translation drift in a seeded direction on top of the usual noise.
        frames[-1] = replace(frames[0], ref=str(n - 1))
    frames = noisy(frames, 900 + seed)
    if drift:
        direction = rng.normal(size=3)
        end = direction * (0.035 / np.linalg.norm(direction))
        frames = [
            replace(f, pose=(*(np.array(f.pose[:3]) + delta).tolist(), *f.pose[3:]))
            for f, delta in zip(frames, np.linspace(np.zeros(3), end, n), strict=True)
        ]
    return planes.Depth(frames)


def furnished(
    cloud: planes.Depth,
    clutter: bool,
    moved: str = "",
    cm: int = 0,
    missing: str = "",
    *,
    tiled: bool = False,
) -> Result:
    walls = []
    meshes = {}
    for i, b in enumerate(SHELL + FURNITURE + (CLUTTER if clutter else [])):
        if b.name == missing:
            continue
        m: Mesh = trimesh.creation.box(extents=b.size)
        m.apply_translation(b.center)
        if b.name == moved:
            m.apply_translation(np.array(MOVES[moved]) * (cm / 100))
        if i < len(SHELL):
            m.update_faces(m.face_normals @ MOVES[b.name] > 0.99)
            m.remove_unreferenced_vertices()
            walls.append(tiles(m) if tiled else m)
        else:
            meshes[b.name if b.name != "c" else f"c{i}"] = m
    shell = trimesh.util.concatenate(walls)
    assert isinstance(shell, Mesh)
    meshes["shell"] = shell
    meta = {key: {"class": key, "material": "wood"} for key in meshes}
    result = Result(b"")
    planes.compare(result, cloud, meshes, meta, "shell", LIMITS)
    return result


def trial(job: tuple[str, int]) -> Counts:
    part, seed = job
    tiled = "tiled" in part
    drift = "drift" in part
    if "isolated" in part:
        isolated = np.zeros((1, len(SURFACES), len(SHIFTS)), int)
        for i, (name, normal) in enumerate(SURFACES.items()):
            if tiled and name in ("rug", "sofa"):
                continue
            depth = planes.Depth(noisy(views(name), 6100 + seed))
            for j, cm in enumerate(SHIFTS):
                override = {"shell": tiles(face(name, cm / 100))} if tiled else {}
                problems = measure(name, depth, cm / 100, None, **override).problems
                if problems:
                    assert abs(cm) > 2 and all(
                        p["surface"] == name
                        or (name == "wall" and p["surface"] == "wall facing +z")
                        for p in problems
                    ), (seed, name, cm, problems)
                    assert np.dot(problems[0]["vectorMm"], normal) * cm < 0
                    isolated[0, i, j] = 1
        return isolated
    if part == "missing":
        for count in (12, 60):
            cloud = furnished_views(count, seed)
            for clutter in (True, False):
                for missing in ("sofa", "cab", "bed"):
                    problems = furnished(cloud, clutter, missing=missing).problems
                    assert not problems, (seed, count, clutter, missing, problems)
        return np.zeros(1, int)
    small = part.endswith("12")
    cloud = furnished_views(12 if small else 60, seed, drift)
    settings = (True, False) if small else (part.endswith("modelled"),)
    # The last row counts findings on other surfaces. Measure all drift
    # outcomes, including false refusals, without asserting on the result.
    hits = np.zeros((len(settings), len(MOVES) + 1, len(SHIFTS)), int)
    for k, clutter in enumerate(settings):
        base = furnished(cloud, clutter, tiled=tiled)
        if not drift:
            assert not base.problems, (seed, clutter, base.problems)
        for i, name in enumerate(MOVES):
            if tiled and not drift and name not in {b.name for b in SHELL}:
                continue
            label = LABELS.get(name, name)
            hits[k, i, 0] = int(any(p["surface"] == label for p in base.problems))
            for j, cm in enumerate(SHIFTS[1:], 1):
                problems = furnished(cloud, clutter, name, cm, tiled=tiled).problems
                if not drift:
                    assert not problems or (
                        abs(cm) > 2 and all(p["surface"] == label for p in problems)
                    ), (seed, clutter, name, cm, problems)
                hits[k, i, j] = int(any(p["surface"] == label for p in problems))
                hits[k, -1, j] += sum(p["surface"] != label for p in problems)
    return hits


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--part", choices=(*BATCHES, "all"), default="all")
    arg = parser.parse_args().part
    with ProcessPoolExecutor(max_workers=4) as pool:
        for part in BATCHES if arg == "all" else (arg,):
            start = perf_counter()
            counts = np.sum(list(pool.map(trial, [(part, seed) for seed in range(20)])), axis=0)
            if part == "missing":
                print(
                    "Missing sofa, cabinet or bed, 12 and 60 views, both clutter settings: 0/240 false refusals"
                )
            else:
                for k, rows in enumerate(counts):
                    names = list(SURFACES if "isolated" in part else MOVES)
                    if part.startswith("tiled"):
                        names = names[: 3 if "isolated" in part else len(SHELL)]
                    print(
                        part, ("modelled" if k == 0 else "omitted") if part.endswith("12") else ""
                    )
                    print("surface    0       -2      +2      -8      +8     -12     +12 cm")
                    for name, row in zip(names, rows[: len(names)], strict=True):
                        print(f"{name:8}", " ".join(f"{n:3}/20 " for n in row))
                    if part.startswith("drift"):
                        print("other findings", rows[-1].tolist())
            print(f"{part} took {perf_counter() - start:.2f} s", flush=True)


if __name__ == "__main__":
    main()
