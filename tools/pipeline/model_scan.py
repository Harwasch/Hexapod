"""Still-only normalization and the GPU mesh stage. Holdouts never reach SfM."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path
from typing import Any

import numpy as np

import arkit_ingest
import capture_bundle as bundle
import fill_depth
import live
import live_payload
from contracts import StageContext, StageOutcome

#: An optional input of the mesh stage: OpenMVS depth maps, already estimated.
DMAPS = "dmaps"


def partition(capture: bundle.Bundle, frames: Path, held: Path) -> dict[str, Any]:
    rows = capture.stills
    count = max(1, round(len(rows) / 10))
    if len(rows) - count < arkit_ingest.MIN_TRACKED_FRAMES:
        raise ValueError("a model needs at least eleven sharp stills")
    # Midpoints of equal time-ordered groups, not a contiguous section of the orbit.
    holdout = {(2 * i + 1) * len(rows) // (2 * count) for i in range(count)}
    train: list[dict[str, Any]] = []
    cameras, names = [], []
    for i, row in enumerate(rows):
        frame = row["frame"]
        original = capture.directory / row["file"]
        if i in holdout:
            shutil.copyfile(original, held / original.name)
            cameras.append({**frame, "file": original.name})
            continue
        name = bundle.frame_name(len(train), ".jpg")
        shutil.copyfile(original, frames / name)
        names.append({"name": name, "original": original.name})
        train.append(
            {
                **frame,
                "index": len(train),
                "timestamp": frame["timestamp"] - rows[0]["frame"]["timestamp"],
            }
        )
    (held / "cameras.json").write_text(json.dumps(cameras))
    return {"schema": "frames_meta/1", "format": "hex-capture-v2", "frames": names, "arkit": train}


def normalize(ctx: StageContext) -> StageOutcome:
    archive, segments = bundle.bundle_input(ctx.input("upload"))
    directory = ctx.work_dir / "capture-bundle"
    if directory.exists():
        shutil.rmtree(directory)
    capture = bundle.unpack(archive, directory, segments)
    meta = partition(capture, ctx.output("frames"), ctx.output("holdout"))
    ctx.output("frames_meta.json").write_text(json.dumps(meta))
    return StageOutcome(
        metrics={
            "frames": len(meta["frames"]),
            "holdout": len(capture.stills) - len(meta["frames"]),
        }
    )


def _progress(ctx: StageContext, phase: str, done: int = 0, total: int = 1) -> None:
    # Count finished commands within this phase. Only the worker can confirm publication.
    payload = {"phase": phase, "done": done, "total": total, "attempt": ctx.attempt}
    ctx.log(live.MODEL_TAG + json.dumps(payload))


def _densify(ctx: StageContext, device: str) -> list[str]:
    return [
        "DensifyPointCloud",
        "scene.mvs",
        "-o",
        "dense.mvs",
        "--resolution-level",
        str(int(ctx.param("densify_resolution_level", 0))),
        "--cuda-device",
        device,
    ]


def _undistort(ctx: StageContext) -> list[list[str]]:
    dense = str(ctx.work_dir)
    return [
        [
            "colmap",
            "image_undistorter",
            "--image_path",
            str(ctx.input("frames")),
            "--input_path",
            str(ctx.input("poses")),
            "--output_path",
            dense,
            "--output_type",
            "COLMAP",
        ],
        ["InterfaceCOLMAP", "-i", dense, "-o", "scene.mvs"],
    ]


def no_gpu(ctx: StageContext) -> list[str]:
    """OpenMVS's flag for a container without a GPU: one handed its depth maps."""
    return ["--cuda-device", "-2"] if ctx.has_input(DMAPS) else []


def depth(ctx: StageContext) -> StageOutcome:
    """Only the depth maps: the part of `openmvs` that needs a GPU (`mesh_split.py`)."""
    ctx.work_dir.mkdir(exist_ok=True)
    undistort, interface = _undistort(ctx)
    threads = ["--max-threads", str(int(ctx.param("threads", 4)))]
    estimate = [*_densify(ctx, "0"), "--fusion-mode", "1"]
    commands = [undistort, [*interface, *threads], [*estimate, *threads]]
    for index, command in enumerate(commands):
        _progress(ctx, "mesh", index, len(commands))
        ctx.run(command)
    out = ctx.output(DMAPS)
    out.mkdir(parents=True, exist_ok=True)
    maps = sorted(ctx.work_dir.glob("depth*.dmap"))
    if not maps:
        raise ValueError("DensifyPointCloud wrote no depth maps")
    for path in maps:
        path.replace(out / path.name)
    return StageOutcome(metrics={"depthMaps": len(maps)})


def openmvs(ctx: StageContext, measured: float | None = None) -> Path:
    """Dense depth, surface and texture; the final surface is `high.ply` in the work dir.

    `measured`: the scan's size over the LiDAR's (`true_scale.py`), for the LiDAR fill.

    The defaults are model-reconstruct's. The scan build's faster path is these params:

    - `fill_lidar`: depth maps first, their holes filled from the phone (`fill_depth.py`),
      then fused by a second DensifyPointCloud that estimates nothing;
    - `surface_triangles`: ReconstructMesh reduces its surface to this many as it builds
      it, and refinement may not subdivide it again. Without it a phone scan makes tens of
      millions of triangles that every later step pays for and packing throws away;
    - `point_spacing`: pixels between the points ReconstructMesh keeps (OpenMVS keeps 2.5).
      Its time grows with their number, and a surface of `surface_triangles` cannot show
      them all;
    - `refine: false`: skip RefineMesh, the slowest step for the least visible gain.

    With a `dmaps` input the depth maps are already estimated (`depth`, on a GPU) and
    nothing here uses one. The undistorted photos are made again rather than sent: it takes
    half a minute and gives the same files.
    """
    # InterfaceCOLMAP resolves images/ relative to the process working directory.
    dense = ctx.work_dir
    dense.mkdir(exist_ok=True)
    threads = str(int(ctx.param("threads", 4)))
    ceiling = int(ctx.param("surface_triangles", 0))
    refine = bool(ctx.param("refine", True))
    spacing = ctx.param("point_spacing")
    fill = bool(ctx.param("fill_lidar", False)) and ctx.has_input(fill_depth.LIDAR)
    given = ctx.has_input(DMAPS)
    if given and refine:
        raise ValueError("RefineMesh needs a GPU: build this one in a single container")
    densify = _densify(ctx, "-2" if given else "0")
    mesh = [
        *_undistort(ctx),
        [*densify, "--fusion-mode", "1"] if fill or given else densify,
    ]
    if fill or given:
        # Saved depth maps are loaded, not estimated again, and must not be filtered a
        # second time: the filter would compare filled pixels with their own neighbours.
        mesh.append([*densify, "--geometric-iters", "0", "--postprocess-dmaps", "0"])
    mesh.append(
        [
            "ReconstructMesh",
            "dense.mvs",
            "-o",
            "surface.mvs",
            *(["--target-face-num", str(ceiling)] if ceiling else []),
            *(["--min-point-distance", str(float(spacing))] if spacing else []),
            *no_gpu(ctx),
        ]
    )
    if refine:
        mesh.append(
            [
                "RefineMesh",
                "dense.mvs",
                "-m",
                "surface.ply",
                "-o",
                "high.mvs",
                "--cuda-device",
                "0",
                "--resolution-level",
                str(int(ctx.param("refine_resolution_level", 0))),
                *(["--max-face-area", "0"] if ceiling else []),
            ]
        )
    for index, command in enumerate(mesh):
        if given and index == 2:
            maps = sorted(ctx.input(DMAPS).glob("depth*.dmap"))
            if not maps:
                raise ValueError("no depth maps to build from")
            for path in maps:
                shutil.move(path, dense / path.name)
        else:
            # The depth maps came first, so the repeated undistortion is not a step back.
            _progress(ctx, "mesh", max(index, 2) if given else index, len(mesh))
            ctx.run(command if index == 0 else [*command, "--max-threads", threads])
        if fill and index == 2:
            with np.load(ctx.input(fill_depth.LIDAR)) as lidar:
                report = fill_depth.fill(dense, ctx.input("poses"), lidar, measured)
            ctx.log(f"lidar fill: {json.dumps(report)}")
    if not refine:
        (dense / "surface.ply").replace(dense / "high.ply")
    _progress(ctx, "texture")
    ctx.run(
        [
            "TextureMesh",
            "dense.mvs",
            "-m",
            "high.ply",
            "-o",
            "atlas.obj",
            "--export-type",
            "obj",
            "--resolution-level",
            str(int(ctx.param("texture_resolution_level", 0))),
            "--max-texture-size",
            str(int(ctx.param("max_texture_size", 8192))),
            *no_gpu(ctx),
            "--max-threads",
            threads,
        ]
    )
    return ctx.work_dir / "atlas.obj"


def reconstruct(ctx: StageContext) -> StageOutcome:
    if ctx.param("backend", "openmvs") != "openmvs":
        raise ValueError("only OpenMVS is enabled")
    ctx = live_payload.observe(ctx)
    source = openmvs(ctx)
    tools = Path(__file__).resolve().parent.parent / "scan-to-scene"
    scene = ctx.output("scene")
    _progress(ctx, "materials")
    ctx.run([sys.executable, str(tools / "materials.py"), str(source)])
    export = [
        [
            "blender",
            "-b",
            "-t",
            "4",
            "--factory-startup",
            "--python-exit-code",
            "1",
            "-P",
            str(tools / "bake.py"),
            "--",
            str(source),
            str(scene),
        ],
        [
            sys.executable,
            str(tools / "refine.py"),
            str(scene / "native.glb"),
            str(ctx.input("holdout")),
            str(scene / "scores"),
            "--iterations",
            "0",
        ],
    ]
    for level, ratio in enumerate(("1", "0.5", "0.2")):
        export.append(
            [
                "gltfpack",
                "-i",
                str(scene / "native.glb"),
                "-o",
                str(scene / f"lod{level}.glb"),
                "-si",
                ratio,
                "-cc",
                "-tc",
                "-tu",
                "-tj",
                "4",
            ]
        )
    for index, command in enumerate(export):
        _progress(ctx, "export", index, len(export))
        ctx.run(command)
    (scene / "native.glb").replace(ctx.output("model.glb"))
    scores = json.loads((scene / "scores" / "iterations.jsonl").read_text())
    return StageOutcome(metrics={"psnr": scores["psnr"], "lpips": scores["lpips"]})
