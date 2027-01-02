"""Still-only normalization and the GPU mesh stage. Holdouts never reach SfM."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np

import arkit_ingest
import capture_bundle as bundle
import even_paint
import fill_depth
import focus_region
import guess_fill
import lidar_surface
import live
import live_payload
import more_partners
import surface_areas
from contracts import StageContext, StageOutcome

#: In the work directory while `high.ply` is a surface joined from areas.
JOINED = "joined-from-areas"

#: What TextureMesh paints where no photo looked, instead of its bright orange: 0x808080.
EMPTY_COLOR = "8421504"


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


def _around(
    ctx: StageContext, focus: arkit_ingest.Focus, measured: float | None
) -> tuple[Path, bool]:
    """The solved cameras that see `focus`, and whether there are enough to build it alone."""
    poses = ctx.input("poses")
    lidar: dict[str, Any] = {}
    if ctx.has_input(fill_depth.LIDAR):
        with np.load(ctx.input(fill_depth.LIDAR)) as planes:
            lidar = dict(planes)
    near, rest = focus_region.photos(poses, focus, lidar, measured)
    ctx.log(f"focus: {len(near)} of {len(near) + len(rest)} photos see it")
    if len(near) < arkit_ingest.MIN_TRACKED_FRAMES:
        return poses, False
    (ctx.work_dir / "roi.txt").write_text(focus_region.box(focus))
    if not rest:
        return poses, True
    kept = ctx.work_dir / "near"
    kept.mkdir(exist_ok=True)
    (ctx.work_dir / "far.txt").write_text("".join(f"{name}\n" for name in rest))
    ctx.run(
        [
            "colmap",
            "image_deleter",
            "--input_path",
            str(poses),
            "--output_path",
            str(kept),
            "--image_names_path",
            str(ctx.work_dir / "far.txt"),
        ]
    )
    return kept, True


def openmvs(
    ctx: StageContext,
    measured: float | None = None,
    focus: arkit_ingest.Focus | None = None,
) -> Path:
    """Dense depth, surface and texture; the final surface is `high.ply` in the work dir.

    `measured`: the scan's size over the LiDAR's (`true_scale.py`), for the LiDAR fill.
    `focus`: build only around this sphere (`focus_region.py`), when enough photos see it.

    The defaults are model-reconstruct's. The scan build's faster path is these params:

    - `fill_lidar`: depth maps first, their holes filled from the phone (`fill_depth.py`),
      then fused by a second DensifyPointCloud that estimates nothing;
    - `surface_triangles`: ReconstructMesh reduces its surface to this many as it builds
      it, and refinement may not subdivide it again. Without it a phone scan makes tens of
      millions of triangles that every later step pays for and packing throws away;
    - `point_spacing`: pixels between the points ReconstructMesh keeps (OpenMVS keeps 2.5).
      Its time grows with their number, and a surface of `surface_triangles` cannot show
      them all;
    - `refine: false`: skip RefineMesh, the slowest step for the least visible gain;
    - `areas`: a power of two; ReconstructMesh that many times side by side, each on its own
      part of the scan (`surface_areas.py`). Not with a focus or RefineMesh.

    Three more, off by default and each on its own, so that one can be undone alone:

    - `more_partners`: depth again, from looser partners, for photos with little of it
      (`more_partners.py`);
    - `fill_guess`: places still without depth take a photo-only model's guess where other
      photos agree with it and none sees past it (`guess_fill.py`). Works without LiDAR;
    - `even_paint`: the patches' colours evened by our own step, which holds each to its
      photos, in place of OpenMVS's (`even_paint.py`).

    None may cost the scan its model: a step that fails leaves the build as it was.

    `surface: lidar` is the quick build: no photo depth and no GPU, the surface comes from
    the phone's LiDAR (`lidar_surface.py`) and only the texture is made here.
    """
    # InterfaceCOLMAP resolves images/ relative to the process working directory.
    dense = ctx.work_dir
    dense.mkdir(exist_ok=True)
    threads = str(int(ctx.param("threads", 4)))
    ceiling = int(ctx.param("surface_triangles", 0))
    refine = bool(ctx.param("refine", True))
    fill = bool(ctx.param("fill_lidar", False)) and ctx.has_input(fill_depth.LIDAR)
    poses, near = ctx.input("poses"), False
    if focus is not None:
        poses, near = _around(ctx, focus, measured)
    densify = [
        "DensifyPointCloud",
        "region.mvs" if near else "scene.mvs",
        "-o",
        "dense.mvs",
        "--resolution-level",
        str(int(ctx.param("densify_resolution_level", 0))),
        "--cuda-device",
        "0",
    ]
    mesh = [
        [
            "colmap",
            "image_undistorter",
            "--image_path",
            str(ctx.input("frames")),
            "--input_path",
            str(poses),
            "--output_path",
            str(dense),
            "--output_type",
            "COLMAP",
        ],
        ["InterfaceCOLMAP", "-i", str(dense), "-o", "scene.mvs"],
    ]
    quick = ctx.param("surface", "photos") == "lidar"
    if quick and not ctx.has_input(fill_depth.LIDAR):
        raise ValueError("a LiDAR surface needs the phone's LiDAR")
    fill = fill and not quick
    more = bool(ctx.param("more_partners", False)) and not quick
    guess = bool(ctx.param("fill_guess", False)) and not quick and focus is None
    # Anything that works on the depth maps needs them before they are fused.
    split = fill or more or guess
    if near and not quick:
        # Importing a region only saves the scene again, so it is a run of its own.
        mesh.append(
            ["DensifyPointCloud", "scene.mvs", "--import-roi-file", "roi.txt", "-o", "region.mvs"]
        )
    estimated = len(mesh)
    if not quick:
        mesh.append([*densify, "--fusion-mode", "1"] if split else densify)
    if split:
        # Saved depth maps are loaded, not estimated again, and must not be filtered a
        # second time: the filter would compare filled pixels with their own neighbours.
        mesh.append([*densify, "--geometric-iters", "0", "--postprocess-dmaps", "0"])
    surface = _surface(ctx, "surface.mvs", ceiling)
    areas = 1 if near or refine else int(ctx.param("areas", 1))
    if not quick:
        mesh.append(surface)
    if refine and not quick:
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
    guesser = guess_fill.Guesser(ctx) if guess else None
    try:
        for index, command in enumerate(mesh):
            _progress(ctx, "mesh", index, len(mesh))
            if command is surface and areas > 1 and _in_areas(ctx, areas, ceiling):
                continue
            argv = command if index == 0 else [*command, "--max-threads", threads]
            if guesser is not None and index == estimated:
                guesser.beside(argv)
            else:
                ctx.run(argv)
            if index == 0:
                _say_no_points(dense / "sparse")
                if guesser is not None:
                    # Beside the photo depth, which it does not need: nobody waits for it twice.
                    guesser.start()
            if more and index == estimated:
                began = time.monotonic()
                # The fusing run picks partners anew, so it needs the same rule.
                mesh[index + 1] += more_partners.again(ctx, [*command, "--max-threads", threads])
                ctx.log(f"more partners took {time.monotonic() - began:.0f} s")
            if fill and index == estimated:
                with np.load(ctx.input(fill_depth.LIDAR)) as lidar:
                    report = fill_depth.fill(
                        dense,
                        ctx.input("poses"),
                        lidar,
                        measured,
                        threads=int(threads),
                        **({"scales_used": guesser.scales} if guesser is not None else {}),
                    )
                ctx.log(f"lidar fill: {json.dumps(report)}")
            if guesser is not None and index == estimated:
                began = time.monotonic()
                guesser.fill(measured, threads=int(threads))
                ctx.log(f"guess fill took {time.monotonic() - began:.0f} s")
    finally:
        if guesser is not None:
            guesser.close()
    if quick:
        built = lidar_surface.build(
            ctx.input("poses"),
            ctx.input(fill_depth.LIDAR),
            dense / "high.ply",
            voxel=float(ctx.param("surface_voxel_m", lidar_surface.VOXEL_M)),
            scale=1.0 if measured is None else measured,
        )
        ctx.log(f"lidar surface: {json.dumps(built)}")
        (dense / "scene.mvs").replace(dense / "dense.mvs")
    elif not refine:
        (dense / "surface.ply").replace(dense / "high.ply")
    _progress(ctx, "texture")
    paint = [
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
        "--empty-color",
        EMPTY_COLOR,
        "--max-threads",
        threads,
    ]
    # The quick build's machine has none of the packages, and its model is soon replaced.
    even = bool(ctx.param("even_paint", False)) and not quick
    if not (even and even_paint.paint(ctx, paint, texture, measured)):
        texture(ctx, paint)
    return ctx.work_dir / "atlas.obj"


def _surface(ctx: StageContext, target: str, ceiling: int) -> list[str]:
    spacing = ctx.param("point_spacing")
    return [
        "ReconstructMesh",
        "dense.mvs",
        "-o",
        target,
        *(["--target-face-num", str(ceiling)] if ceiling else []),
        *(["--min-point-distance", str(float(spacing))] if spacing else []),
    ]


def texture(ctx: StageContext, command: list[str]) -> None:
    """Run TextureMesh. It aborts on some surfaces: one joined from areas is then built again
    in one piece, because the photo depth it comes from is the part that was paid for."""
    joined = ctx.work_dir / JOINED
    try:
        ctx.run(command)
    except subprocess.CalledProcessError as error:
        if not joined.exists():
            raise
        ctx.log(f"areas: TextureMesh refused the joined surface ({error.returncode})")
        joined.unlink()
        whole = _surface(ctx, "surface.mvs", int(ctx.param("surface_triangles", 0)))
        ctx.run([*whole, "--max-threads", str(int(ctx.param("threads", 4)))])
        (ctx.work_dir / "surface.ply").replace(ctx.work_dir / "high.ply")
        ctx.run(command)


def _in_areas(ctx: StageContext, count: int, ceiling: int) -> bool:
    """`surface.ply` built in `count` areas at once; False when it has to be built whole."""
    dense = ctx.work_dir
    clouds = [dense / f"cloud{number}.ply" for number in range(count)]

    def one(number: int, triangles: int, threads: int) -> None:
        command = _surface(ctx, f"area{number}.mvs", triangles)
        own = ["-p", f"cloud{number}.ply", "--import-roi-file", f"area{number}.txt"]
        ctx.run([*command, *own, "--max-threads", str(threads)])

    try:
        points = surface_areas.sample(dense)
        boxes = surface_areas.areas(points, count)
        for number, box in enumerate(boxes):
            (dense / f"area{number}.txt").write_text(surface_areas.region(box, points))
        triangles = [int(ceiling * share) for share in surface_areas.shares(boxes, points)]
        held = surface_areas.split(dense / "dense.ply", boxes, clouds)
        at_once = surface_areas.together(held, float(ctx.param("point_spacing") or 2.5))
        ctx.log(f"areas: {held} points, {at_once} at a time")
        threads = max(1, int(ctx.param("threads", 4)) // at_once)
        with ThreadPoolExecutor(at_once) as pool:
            waiting = [pool.submit(one, n, triangles[n], threads) for n in range(len(boxes))]
            try:
                for area in waiting:
                    area.result()
            except Exception:
                pool.shutdown(cancel_futures=True)
                raise
        pieces = [(dense / f"area{number}.ply", box) for number, box in enumerate(boxes)]
        surface_areas.join(pieces, dense / "surface.ply")
        faces = surface_areas.tidy(dense / "surface.ply")
    except Exception as error:
        # Whatever it was, an area with nothing in it for one: the depth is paid for, and
        # the surface in one piece needs none of this.
        ctx.log(f"areas: not possible here, building in one piece: {error!r}"[:500])
        return False
    finally:
        for cloud in clouds:
            cloud.unlink(missing_ok=True)
    (dense / JOINED).touch()
    ctx.log(f"areas: {faces} triangles from {len(boxes)}")
    return True


def _say_no_points(sparse: Path) -> None:
    """Tell InterfaceCOLMAP that a model has no points, as the phone's own cameras do.

    It reads the first point of a binary file without looking at the count before it. With
    none there, the point and how many photos see it are whatever was in memory: one scan
    went through and the next filled 16 GB. It looks for a text file first, and reads an
    empty one as no points.
    """
    points = sparse / "points3D.bin"
    if points.is_file() and points.stat().st_size == 8:
        (sparse / "points3D.txt").write_text("")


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
