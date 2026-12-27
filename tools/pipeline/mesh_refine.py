"""Photometric improvement of a private photo-mesh generation."""

from __future__ import annotations

import json
import shutil
from importlib import import_module
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt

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
            "4",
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
            "4",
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
            "4",
        ]
    )


def improve(ctx: StageContext) -> Path:
    if ctx.param("improve") == "texture":
        return texture(ctx)
    if ctx.param("improve") == "detail":
        root = ctx.work_dir
        model_scan._progress(ctx, "mesh", 0, 4)
        adjust(root)
        ctx.run(["InterfaceCOLMAP", "-i", str(root), "-o", "scene.mvs", "--max-threads", "4"])
        model_scan._progress(ctx, "mesh", 1, 4)
        densify(ctx, "scene.mvs", neighbors=True)
        model_scan._progress(ctx, "mesh", 2, 4)
        adaptive(root)
        model_scan._progress(ctx, "mesh", 3, 4)
        refine(ctx, "adaptive.ply")
        return texture(ctx)
    raise ValueError("unknown mesh improvement")
