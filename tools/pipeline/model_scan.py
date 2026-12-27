"""Still-only normalization and the GPU mesh stage. Holdouts never reach SfM."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path
from typing import Any

import arkit_ingest
import capture_bundle as bundle
import live
import live_payload
from contracts import StageContext, StageOutcome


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


def openmvs(ctx: StageContext) -> Path:
    # InterfaceCOLMAP resolves images/ relative to the process working directory.
    dense = ctx.work_dir
    dense.mkdir(exist_ok=True)
    mesh = [
        [
            "colmap",
            "image_undistorter",
            "--image_path",
            str(ctx.input("frames")),
            "--input_path",
            str(ctx.input("poses")),
            "--output_path",
            str(dense),
            "--output_type",
            "COLMAP",
        ],
        ["InterfaceCOLMAP", "-i", str(dense), "-o", "scene.mvs"],
        [
            "DensifyPointCloud",
            "scene.mvs",
            "-o",
            "dense.mvs",
            "--resolution-level",
            str(int(ctx.param("densify_resolution_level", 0))),
            "--cuda-device",
            "0",
        ],
        ["ReconstructMesh", "dense.mvs", "-o", "surface.mvs"],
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
        ],
    ]
    if ctx.param("_mesh_source"):
        # Exporting neighbours exits immediately. Read them from the fused scene.
        mesh.insert(
            3,
            [
                "DensifyPointCloud",
                "dense.mvs",
                "--output-view-neighbors-file",
                "neighbors.txt",
                "--tower-mode",
                "0",
            ],
        )
    for index, command in enumerate(mesh):
        _progress(ctx, "mesh", index, len(mesh))
        ctx.run(command if index == 0 else [*command, "--max-threads", "4"])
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
            "--max-threads",
            "4",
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
