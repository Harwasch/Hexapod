"""Photometric improvement of a private photo-mesh generation."""

from __future__ import annotations

import json
import shutil
from dataclasses import replace
from importlib import import_module
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt

import arkit_ingest
import arkit_refine
import model_scan
from contracts import StageContext


def weights(root: Path) -> None:
    """Soft priors for TextureMesh's visible-face gradient and incidence score.

    A soft bound keeps sole-coverage views eligible even on featureless walls.
    Sidecars are local to this call. The image patch reads one per view.
    """
    views = json.loads((root / "quality.json").read_text())
    median = max(float(np.median([v["sharpness"] for v in views.values()])), 1e-6)
    for name, view in views.items():
        weight = np.clip(np.sqrt(view["sharpness"] / median), 0.5, 2)
        (root / "images" / (name + ".weight")).write_text(str(weight))


def texture(
    ctx: StageContext, mesh: str = "high.ply", scene: str = "dense.mvs", output: str = "atlas.obj"
) -> Path:
    model_scan._progress(ctx, "texture")
    weights(ctx.work_dir)
    ctx.run(
        [
            "TextureMesh",
            scene,
            "-m",
            mesh,
            "-o",
            output,
            "--export-type",
            "obj",
            "--resolution-level",
            "0",
            "--max-texture-size",
            str(ctx.param("max_texture_size", 8192)),
            "--global-seam-leveling",
            "1",
            "--local-seam-leveling",
            "1",
            "--cost-smoothness-ratio",
            "0.25",
            "--max-threads",
            str(ctx.param("threads", 4)),
        ]
    )
    return ctx.work_dir / output


Array = npt.NDArray[Any]


def adjust(root: Path) -> None:
    """One short fixed-intrinsics BA. Refuse to move the room on a bad fit."""
    py = import_module("pycolmap")
    sparse = root / "sparse"
    original = py.Reconstruction(sparse)
    original.update_point_3d_errors()
    model = py.Reconstruction(sparse)
    checks: list[dict[str, Any]] = []
    report = arkit_refine.empty_report()
    report.update(
        reprojectionBeforePx=original.compute_mean_reprojection_error(),
        gauge={"scaleChecks": checks},
    )
    candidate = root / "adjusted"
    try:
        arkit_refine.bundle_adjust(
            py,
            model,
            lens=False,
            original=original,
            scale_checks=checks,
            phase="detail",
            iterations=10,
        )
        arkit_refine.finish(py, original, model, candidate, False, report)
    except ValueError as error:
        report["fallbackReason"] = str(error)
    if report["status"] == "accepted":
        shutil.rmtree(sparse)
        candidate.rename(sparse)
    (root / "adjustment.json").write_text(json.dumps(report))


def read_ply(path: Path, *, cloud: bool = False) -> tuple[Array, Array]:
    ply = import_module("plyfile")
    data = ply.PlyData.read(
        str(path), known_list_len={} if cloud else {"face": {"vertex_indices": 3}}
    )
    xyz = np.column_stack([data["vertex"][k] for k in "xyz"])
    if not np.isfinite(xyz).all() or not len(xyz):
        raise ValueError("invalid surface")
    return xyz, np.empty((0, 3), int) if cloud else np.asarray(data["face"]["vertex_indices"])


def write_ply(path: Path, vertices: Array, faces: Array) -> None:
    ply = import_module("plyfile")
    v = np.empty(len(vertices), dtype=[(axis, "f4") for axis in "xyz"])
    for i, axis in enumerate("xyz"):
        v[axis] = vertices[:, i]
    f = np.empty(len(faces), dtype=[("vertex_indices", "i4", (3,))])
    f["vertex_indices"] = faces
    ply.PlyData([ply.PlyElement.describe(v, "vertex"), ply.PlyElement.describe(f, "face")]).write(
        str(path)
    )


def split(
    vertices: Array, faces: Array, target: Array, subdivide_m: float, rebuild_m: float
) -> tuple[Array, Array]:
    """Split via a fan, keeping every common edge intact (no T junctions).

    Only the highest error class replaces the centre with measured geometry.
    The middle class gives photometric refinement more degrees of freedom.
    """
    centres = vertices[faces].mean(axis=1)
    error = np.linalg.norm(target - centres, axis=1)
    affected = error > subdivide_m
    wrong = error > rebuild_m
    centres[wrong] = target[wrong]
    selected = faces[affected]
    extra = len(vertices) + np.arange(len(selected))
    triangles = [
        np.column_stack((selected[:, i], selected[:, (i + 1) % 3], extra)) for i in range(3)
    ]
    return np.vstack((vertices, centres[affected])), np.vstack((faces[~affected], *triangles))


def project(vertices: Array, faces: Array, points: Array) -> Array:
    """Robust signed point-to-plane error against the fused full resolution depths.

    Reject unsupported changes: eight samples within 10 cm and median absolute
    deviation <=1 cm. These are conservative policy limits, pending real scans.
    """
    tree = import_module("scipy.spatial").cKDTree(points)
    target = np.empty((len(faces), 3), dtype=np.float32)
    for i in range(0, len(faces), 65536):
        tri = vertices[faces[i : i + 65536]]
        centre = tri.mean(axis=1)
        normal = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        normal /= np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), 1e-12)
        distances, ids = tree.query(centre, k=8, workers=2)
        if len(points) < 8:
            raise ValueError("insufficient dense support")
        heights = np.einsum("ijk,ik->ij", points[ids] - centre[:, None], normal)
        median = np.median(heights, axis=1)
        deviation = np.median(abs(heights - median[:, None]), axis=1)
        median[(distances[:, -1] > 0.10) | (deviation > 0.01)] = 0
        target[i : i + len(tri)] = centre + normal * median[:, None]
    return target


def adaptive(root: Path) -> None:
    vertices, faces = read_ply(root / "high.ply")
    dense, _ = read_ply(root / "dense.ply", cloud=True)
    target = project(vertices, faces, dense)
    write_ply(root / "adaptive.ply", *split(vertices, faces, target, 0.01, 0.04))


def densify(ctx: StageContext, scene: str, *, neighbors: bool) -> None:
    ctx.run(
        [
            "DensifyPointCloud",
            scene,
            "-o",
            "dense.mvs",
            "--resolution-level",
            "0",
            "--max-resolution",
            "8192",
            "--cuda-device",
            "0",
            "--max-threads",
            str(ctx.param("threads", 4)),
            "--tower-mode",
            "0",
            *(["--view-neighbors-file", "neighbors.txt"] if neighbors else []),
        ]
    )


def refine(ctx: StageContext, source: str) -> None:
    ctx.run(
        [
            "RefineMesh",
            "dense.mvs",
            "-m",
            source,
            "-o",
            "high.mvs",
            "--resolution-level",
            "0",
            "--decimate",
            "1",
            "--close-holes",
            "30",
            "--max-face-area",
            "16",
            "--cuda-device",
            "0",
            "--max-threads",
            str(ctx.param("threads", 4)),
        ]
    )


def improve(ctx: StageContext) -> Path:
    if ctx.param("improve") == "texture":
        return texture(ctx)
    if ctx.param("improve") == "area":
        return area(ctx)
    if ctx.param("improve") == "detail":
        root = ctx.work_dir
        model_scan._progress(ctx, "mesh", 0, 4)
        adjust(root)
        ctx.run(
            [
                "InterfaceCOLMAP",
                "-i",
                str(root),
                "-o",
                "scene.mvs",
                "--max-threads",
                str(ctx.param("threads", 4)),
            ]
        )
        model_scan._progress(ctx, "mesh", 1, 4)
        densify(ctx, "scene.mvs", neighbors=True)
        model_scan._progress(ctx, "mesh", 2, 4)
        adaptive(root)
        model_scan._progress(ctx, "mesh", 3, 4)
        refine(ctx, "adaptive.ply")
        return texture(ctx)
    raise ValueError("unknown mesh improvement")


def sees(point: Array, radius: float, intrinsics: tuple[float, float, float, float]) -> bool:
    """Sphere vs inward-facing frustum planes in the COLMAP camera frame."""
    x, y, z = point
    fx, fy, cx, cy = intrinsics
    if z + radius <= 0 or np.linalg.norm(point) > radius + arkit_ingest.FOCUS_REACH_M:
        return False
    return all(
        a * b + c * z >= -radius * np.hypot(a, c)
        for a, b, c in [(fx, x, cx), (-fx, x, 1 - cx), (fy, y, cy), (-fy, y, 1 - cy)]
    )


def local_inputs(root: Path, local: Path, focus: arkit_ingest.Focus, border: float) -> int:
    centre, radius = focus
    py = import_module("pycolmap")
    model = py.Reconstruction(root / "sparse")
    quality = json.loads((root / "quality.json").read_text())
    names = []
    for i in sorted(model.reg_image_ids()):
        image = model.images[i]
        camera = image.camera
        k = camera.calibration_matrix()
        intrinsics = (
            k[0, 0] / camera.width,
            k[1, 1] / camera.height,
            k[0, 2] / camera.width,
            k[1, 2] / camera.height,
        )
        if sees(image.cam_from_world() * centre, radius + border, intrinsics):
            names.append(image.name)
    with np.load(root / "visibility.npz", allow_pickle=False) as samples:
        names = sorted(
            name
            for name in names
            if name in samples
            and np.any(np.linalg.norm(samples[name] - centre, axis=1) <= radius + border)
        )
    if len(names) < arkit_ingest.MIN_TRACKED_FRAMES:
        raise ValueError("too few cameras see the focus area")
    if len(names) > 120:
        names = [names[i] for i in np.linspace(0, len(names) - 1, 120, dtype=int)]
    for i in list(model.reg_image_ids()):
        image = model.images[i]
        if image.name not in names:
            model.deregister_frame(image.frame_id)
    (local / "sparse").mkdir(parents=True)
    (local / "images").mkdir()
    for name in names:
        (local / "images" / name).hardlink_to(root / "images" / name)
    model.write_binary(local / "sparse")
    (local / "quality.json").write_text(json.dumps({name: quality[name] for name in names}))
    np.savetxt(local / "roi.txt", np.vstack((np.eye(3), centre, np.full(3, radius + border))))
    return len(names)


def stitch(
    vertices: Array, faces: Array, target: Array, focus: arkit_ingest.Focus, border: float
) -> tuple[Array, Array, Array]:
    """Lift a conforming subdivision to the local reconstruction in the fixed parent gauge.

    Use parent edge indices verbatim. The new interior samples fade to zero
    displacement over the collar. An empty intersection cannot replace a room.
    """
    centre, radius = focus
    original = vertices[faces].mean(axis=1)
    distance = np.linalg.norm(original - centre, axis=1)
    if not (distance <= radius).any():
        raise ValueError("no surface in the focus area")
    mask = distance < radius + border
    blend = np.clip((radius + border - distance[mask]) / border, 0, 1)
    lifted = original[mask] + blend[:, None] * (target[mask] - original[mask])
    if not np.isfinite(lifted).all():
        raise ValueError("non-finite local surface")
    chosen = faces[mask]
    ids = len(vertices) + np.arange(len(chosen))
    patch = np.vstack(
        [np.column_stack((chosen[:, i], chosen[:, (i + 1) % 3], ids)) for i in range(3)]
    )
    return np.vstack((vertices, lifted)), patch, mask


def merge(parent: Path, patch: Path, mask: Array, indices: Array, vertices: Array) -> None:
    """Replace selected OBJ faces. Preserve original UVs and pages everywhere else."""
    from mesh_lods import _materials, _vertices

    actual = _vertices(patch)
    # A reindex or geometry edit by TextureMesh must never open the border.
    if actual.shape != vertices[indices].shape or not np.allclose(
        actual, vertices[indices], atol=1e-5, rtol=0
    ):
        raise ValueError("texturing moved the patch off the parent")
    old, pages = _materials(parent)
    _, added = _materials(patch)
    if not old or not pages or not added:
        raise ValueError("untextured focus patch")
    prefix = f"atlas_patch_{len(pages)}_"
    with old.open("a") as mtl:
        for j, (name, page) in enumerate(added.items()):
            tile = prefix + str(j) + page.suffix
            shutil.copyfile(page, parent.parent / tile)
            mtl.write(f"\nnewmtl {prefix}{name}\nKd 1 1 1\nmap_Kd {tile}\n")
    merged = parent.with_suffix(".new")
    face = uv = count = 0
    with parent.open() as base, merged.open("w") as out, patch.open() as incoming:
        for line in base:
            if line.startswith("v "):
                count += 1
            if line.startswith("vt "):
                uv += 1
            if line.startswith("f "):
                face += 1
                if mask[face - 1]:
                    continue
            out.write(line)
        if face != len(mask):
            raise ValueError("parent topology changed")
        for x, y, z in vertices[count:]:
            out.write(f"v {x} {y} {z}\n")
        seen = 0
        for line in incoming:
            if line.startswith("vt "):
                out.write(line)
            elif line.startswith("usemtl "):
                out.write("usemtl " + prefix + line.split()[1] + "\n")
            elif line.startswith("f "):
                corners = []
                for corner in line.split()[1:]:
                    v, t = map(int, corner.split("/")[:2])
                    corners.append(f"{indices[v - 1] + 1}/{uv + t}")
                out.write("f " + " ".join(corners) + "\n")
                seen += 1
        if seen != 3 * int(mask.sum()):
            raise ValueError("incomplete patch")
    merged.replace(parent)


def area(ctx: StageContext) -> Path:
    from mesh_lods import _vertices

    root = ctx.work_dir
    focus = arkit_ingest.focus_of(ctx.param("focus"))
    if focus is None:
        raise ValueError("missing focus")
    border = min(0.5, focus[1] * 0.25)
    local = root / "local"
    model_scan._progress(ctx, "mesh", 0, 5)
    count = local_inputs(root, local, focus, border)
    ctx.log(f"Focus uses {count} parent cameras")
    sub = replace(ctx, work_dir=local)
    sub.run(
        [
            "InterfaceCOLMAP",
            "-i",
            str(local),
            "-o",
            "scene.mvs",
            "--max-threads",
            str(ctx.param("threads", 4)),
        ]
    )
    sub.run(
        [
            "DensifyPointCloud",
            "scene.mvs",
            "--import-roi-file",
            "roi.txt",
            "-o",
            "roi.mvs",
            "--max-threads",
            str(ctx.param("threads", 4)),
        ]
    )
    model_scan._progress(ctx, "mesh", 1, 5)
    densify(sub, "roi.mvs", neighbors=False)
    model_scan._progress(ctx, "mesh", 2, 5)
    sub.run(
        [
            "ReconstructMesh",
            "dense.mvs",
            "-o",
            "surface.mvs",
            "--max-threads",
            str(ctx.param("threads", 4)),
        ]
    )
    model_scan._progress(ctx, "mesh", 3, 5)
    refine(sub, "surface.ply")
    model_scan._progress(ctx, "mesh", 4, 5)
    points, _ = read_ply(local / "high.ply")
    parent = root / "atlas.obj"
    vertices = _vertices(parent)
    with parent.open() as handle:
        faces = np.fromiter(
            (
                int(c.split("/")[0]) - 1
                for row in handle
                if row.startswith("f ")
                for c in row.split()[1:]
            ),
            dtype=np.int32,
        ).reshape(-1, 3)
    centre, radius = focus
    near = np.linalg.norm(vertices[faces].mean(1) - centre, axis=1) < radius + border
    target = vertices[faces].mean(1)
    target[near] = project(vertices, faces[near], points)
    joined, patch, mask = stitch(vertices, faces, target, focus, border)
    indices, inverse = np.unique(patch.ravel(), return_inverse=True)
    write_ply(local / "patch.ply", joined[indices], inverse.reshape(-1, 3))
    obj = texture(sub, "patch.ply", output="patch.obj")
    merge(parent, obj, mask, indices, joined)
    write_ply(root / "high.ply", joined, np.vstack((faces[~mask], patch)))
    return parent
