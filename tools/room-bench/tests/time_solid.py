"""Run from room-bench with PYTHONPATH=. .venv/bin/python tests/time_solid.py."""

import gc
import os
import sys
import tempfile
import threading
from collections.abc import Iterator
from pathlib import Path
from time import perf_counter

import numpy as np
import trimesh
from agent.geometry import Frame
from PIL import Image
from trimesh.visual.texture import TextureVisuals

from room_bench.model import Model
from room_bench.planes import Depth, Scan, _faces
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


def training() -> Iterator[Frame]:
    """160 simulated downward views of the benchmark floor, with pose and range noise."""
    sys.path.append(str(Path(__file__).resolve().parents[2] / "live"))
    from noisy import noisy
    from sim.room import look

    image = np.full((256, 192, 3), 160, np.uint8)
    xy = np.indices(image.shape[:2])[::-1].reshape(2, -1).T + 0.5
    for i in range(160):
        x, z = (i % 16 - 7.5) * 1.35, (i // 16 - 4.5) * 1.55
        eye = (x, 1.7, z)
        pose = look(eye, (x, 0.0, z - 0.5))
        frame = Frame(str(i), pose, (212.0, 212.0, 96.0, 128.0), image, simulated=True)
        frame.depth = (-1700 / frame.rays(xy)[:, 1]).astype("<u2").reshape(image.shape[:2])
        yield noisy([frame], 8000 + i)[0]


def peak_rss(done: threading.Event, peak: list[int]) -> None:
    """Sample summed resident pages of this process and its splitter children."""
    while not done.is_set():
        children = []
        for path in Path("/proc/self/task").glob("*/children"):
            try:
                children.extend(path.read_text().split())
            except OSError:
                pass
        total = 0
        for pid in ["self", *children]:
            try:
                total += int(Path(f"/proc/{pid}/statm").read_text().split()[1])
            except (OSError, IndexError):
                pass
        peak[0] = max(peak[0], total * os.sysconf("SC_PAGE_SIZE"))
        done.wait(0.05)


def load_scan() -> Scan:
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "scan.glb"
        grid(1000, 750).export(path)
        gc.collect()
        done = threading.Event()
        peak = [0]
        monitor = threading.Thread(target=peak_rss, args=(done, peak), daemon=True)
        monitor.start()
        start = perf_counter()
        scan = Scan.load(path.parent)
        elapsed = perf_counter() - start
        done.set()
        monitor.join()
        assert scan is not None and len(scan.triangles) == 1500000
        print(
            f"scan 1500000 triangles {elapsed:.2f} s, retained {scan.triangles.nbytes / 2**20:.2f} MiB, process peak {peak[0] / 2**20:.0f} MiB",
            flush=True,
        )
        # Successful room checks never consult the scan. Time a separate
        # query over the entire floor so the worst populated band is tested.
        (floor,) = _faces("shell", grid(1, 1), LIMITS)
        start = perf_counter()
        distance = scan.support(floor, LIMITS)
        assert distance is not None and distance < 1e-6
        print(f"full floor scan query {perf_counter() - start:.2f} s", flush=True)
        return scan


if __name__ == "__main__":
    print("workers", LIMITS.workers, flush=True)
    print("frames  check       seconds   peak MiB   verdict", flush=True)
    for count in (0, 160):
        start = perf_counter()
        depth = Depth(training()) if count else None
        if depth is not None:
            assert len(depth.eyes) == count
            print(f"prepare {count} views {perf_counter() - start:.2f} s", flush=True)
            depth.scan = load_scan()
        with tempfile.TemporaryDirectory() as folder:
            for label, changed, color in [
                ("first", False, 0),
                ("one change", True, 0),
                ("textures", True, 200),
            ]:
                data = generate(changed, color)
                gc.collect()
                done = threading.Event()
                peak = [0]
                monitor = threading.Thread(target=peak_rss, args=(done, peak), daemon=True)
                monitor.start()
                result = check(data, Path(folder), depth=depth)
                done.set()
                monitor.join()
                print(
                    f"{count:6}  {label:10} {result.timings['total']:7.2f}   {peak[0] / 2**20:8.0f}   {result.summary()}",
                    flush=True,
                )
                if not result.passed:
                    print([p["text"] for p in result.problems], flush=True)
                del result, data
