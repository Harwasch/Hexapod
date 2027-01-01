"""Run from room-bench with PYTHONPATH=. .venv/bin/python tests/time_solid.py."""

import resource
import tempfile
from pathlib import Path

import numpy as np
import trimesh
from PIL import Image
from trimesh.visual.texture import TextureVisuals

from room_bench.model import Model, header
from room_bench.solid import LIMITS, check

Mesh = trimesh.Trimesh
PROFILES = {
    "bowl": [
        (0, 0),
        (0.04, 0),
        (0.09, 0.03),
        (0.12, 0.08),
        (0.115, 0.08),
        (0.085, 0.035),
        (0.038, 0.006),
        (0, 0.006),
    ],
    "mug": [(0, 0), (0.04, 0), (0.04, 0.1), (0.036, 0.1), (0.036, 0.005), (0, 0.005)],
    "vase": [
        (0, 0),
        (0.05, 0),
        (0.08, 0.08),
        (0.03, 0.2),
        (0.045, 0.26),
        (0.04, 0.26),
        (0.025, 0.2),
        (0.074, 0.08),
        (0.045, 0.006),
        (0, 0.006),
    ],
}
KINDS = (*PROFILES, "blanket", "cushion", "sofa", "tree")


def curved(kind: str, index: int = 0, sections: int = 400) -> Mesh:
    if kind in PROFILES:
        m = trimesh.creation.revolve(np.array(PROFILES[kind]), sections=sections)
        m.apply_transform(trimesh.transformations.rotation_matrix(-np.pi / 2, [1, 0, 0]))  # type: ignore[no-untyped-call]
    else:
        axes, amp, seed = {
            "cushion": ([0.25, 0.09, 0.25], 0.01, 0),
            "blanket": ([0.8, 0.05, 0.5], 0.007, 1),
            "sofa": ([0.9, 0.4, 0.45], 0.03, 2),
            "tree": ([0.4, 0.9, 0.4], 0.05, 3),
        }[kind]
        if kind == "blanket":
            m = trimesh.creation.box(extents=axes)
            for _ in range(4 + index % 2):
                m = m.subdivide()
        else:
            m = (
                trimesh.creation.uv_sphere(count=[102, 124])
                if kind == "cushion" and index == 2
                else trimesh.creation.icosphere(subdivisions=5)
            )
            m.apply_scale(axes)
        rng = np.random.default_rng(seed)
        wave = rng.normal(size=(6, 3)) * 12
        phase = rng.uniform(0, 6, 6)
        m.vertices += (
            m.vertex_normals * (amp * np.sin(m.vertices @ wave.T + phase).sum(1) / 3)[:, None]
        )
        # Give soft goods a level seat, and the crown a trunk and foot.
        if kind == "tree":
            m.apply_translation([0, 0.5 - m.bounds[0, 1], 0])
            tree = trimesh.util.concatenate([m, box((0.18, 0.7, 0.18)), box((0.55, 0.05, 0.55))])
            assert isinstance(tree, Mesh)
            m = tree
        else:
            m.vertices[:, 1] = np.maximum(m.vertices[:, 1], m.bounds[0, 1] + 0.2 * m.extents[1])
            m.vertices[:, 1] -= m.bounds[0, 1]
    m.apply_scale(1 + 0.035 * index)  # type: ignore[no-untyped-call]
    return m


def box(size: tuple[float, float, float]) -> Mesh:
    part: Mesh = trimesh.creation.box(extents=size)
    part.apply_translation([0, size[1] / 2, 0])
    return part


def grid(nx: int, nz: int) -> Mesh:
    x, z = np.meshgrid(np.linspace(-12, 12, nx + 1), np.linspace(-9, 9, nz + 1))
    points = np.column_stack([x.ravel(), np.zeros(x.size), z.ravel()])
    i = np.arange(x.size).reshape(x.shape)[:-1, :-1].reshape(-1, 1)
    faces = np.vstack((i + [0, nx + 1, 1], i + [1, nx + 1, nx + 2]))
    return Mesh(points, faces, process=False)


def generate(changed: bool = False, paint: int = 0) -> bytes:
    floor = grid(300, 250)
    x, _, z = floor.vertices.T
    floor.vertices[:, 1] = 0.00015 * np.cos(x * 0.8) * np.sin(z * 0.8)
    parts = [floor, grid(250, 180).apply_translation([0, 4, 0])]
    for side in (-1, 1):
        wall = grid(150, 50)
        wall.vertices = wall.vertices[:, [0, 2, 1]] * [1, 4 / 18, 1] + [0, 2, side * 9]
        parts.append(wall)
        wall = grid(150, 50)
        wall.vertices = wall.vertices[:, [1, 2, 0]] * [1, 4 / 18, 18 / 24] + [side * 12, 2, 0]
        parts.append(wall)
    parts.append(box((12, 0.04, 0.8)).apply_translation([0, 2.36, 8]))
    shell = trimesh.util.concatenate(parts)
    assert isinstance(shell, Mesh)
    model = Model({"shell": shell, "rug": box((2, 0.012, 3)).apply_translation([10, 0, 7])}, [])
    for j in range(59):
        x0, z0 = (j % 8 - 3.5) * 2.6, (j // 8) * 2.2 - 7.5
        y = 0.0
        if j < 20:
            kind = KINDS[j % len(KINDS)]
            mesh = curved(kind, j // len(KINDS), 400 + j * 5)
            if changed and j == 5:
                mesh.apply_scale([1.05, 1, 1.05])  # type: ignore[no-untyped-call]
        else:
            kind = "block"
            mesh = box((0.36, 0.2, 0.36))
            if j >= 54:
                x0, y, z0 = (j - 56) * 2, 2.4, 8
            elif j >= 48:
                y = 0.2
                z0 -= 2.2
        mesh.apply_translation([x0, y, z0])
        if j == 0:
            mesh.visual = TextureVisuals(
                uv=np.zeros((len(mesh.vertices), 2)),
                image=Image.new("RGB", (128, 128), (paint, 40, 80)),
            )  # type: ignore[no-untyped-call]
        model.meshes[f"{kind}{j}"] = mesh
    for name in model.meshes:
        model.rows.append(
            {
                "name": name,
                "class": name,
                "massKg": 2,
                "material": "wood",
                "movable": name != "shell",
            }
        )
    return model.encode(draft=True)


if __name__ == "__main__":
    print("workers", LIMITS.workers, flush=True)
    with tempfile.TemporaryDirectory() as folder:
        for label, changed, color in [
            ("cold", False, 0),
            ("one change", True, 0),
            ("paint", True, 200),
        ]:
            result = check(generate(changed, color), Path(folder))
            print(label, result.summary(), result.timings, flush=True)
            print(
                {
                    node["name"]: len(node.get("children", []))
                    for node in header(result.data)["nodes"]
                    if node.get("extras", {}).get("movable")
                },
                flush=True,
            )
            if not result.passed:
                print([p["text"] for p in result.problems], flush=True)
        print(
            "Peak KiB (parent, largest child)",
            resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
        )
