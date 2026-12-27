"""Isolated L4 comparison on one local video bundle. See docs/MESH_REUSE.md."""

from __future__ import annotations

import argparse
import csv
import json
import runpy
import shutil
import sys
import tempfile
import time
from collections import defaultdict
from importlib import import_module
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
from PIL import Image

import arkit_ingest
import capture_bundle
import mesh_cache
import mesh_estimate
import mesh_lods
import phone_depth
from adapters import LocalTransfer
from contracts import StageContext
from plan import plan_recipe
from recipe import load_recipe

TIMEOUT = 2700
HOURLY = 1.20  # conservative L4 plus 4 cores and 16 GiB, repository prices
FRAMES = 48
Row = dict[str, Any]
Array = npt.NDArray[Any]
TOOLS = Path(__file__).resolve().parent.parent / "scan-to-scene"


def partition(rows: list[Row]) -> tuple[list[int], list[int]]:
    valid = [i for i, row in enumerate(rows) if row.get("depth") is not None]
    if len(valid) < 4 or len(rows) < 14:
        raise ValueError("need four raw LiDAR holdouts and ten training images")
    held = [valid[(2 * i + 1) * len(valid) // 8] for i in range(4)]
    return [i for i in range(len(rows)) if i not in held], held


def geometry(sensor: Array, render: Array, confidence: Array) -> tuple[float, float]:
    valid = np.isfinite(sensor) & (sensor > 0) & (confidence >= 1)
    matched = valid & np.isfinite(render) & (render > 0)
    if not matched.any():
        raise ValueError("no reliable LiDAR overlap")
    return float(abs(sensor[matched] - render[matched]).mean()), float(matched.sum() / valid.sum())


def table(rows: list[Row], billing: Path | None = None) -> str:
    costs: dict[str, float] = defaultdict(float)
    if billing:
        with billing.open() as handle:
            for record in csv.DictReader(handle):
                costs[record["Object ID"]] += float(record["Cost"])
    lines = ["level   path          PSNR dB   LPIPS   MAE mm  coverage   wall min   Modal USD"]
    for r in rows:
        usd = f"{costs[r['app']]:.4f}" if r["app"] in costs else "pending"
        lines.append(
            f"{r['level']:<8}{r['path']:<13}{r['psnr']:8.2f}{r['lpips']:8.4f}"
            f"{1000 * r['mae']:9.2f}{r['coverage']:10.1%}{r['seconds'] / 60:11.2f}{usd:>12}"
        )
    return "\n".join(lines)


def prepare(ctx: StageContext, held: Path, focus: Row | None) -> None:
    arkit_ingest.normalize(ctx)
    meta = ctx.output("frames_meta.json")
    records = json.loads(meta.read_text())
    rows = records["arkit"]
    train, test = partition(rows)
    if focus:
        subset = arkit_ingest.select_frames(
            [rows[i] for i in train], FRAMES, focus=arkit_ingest.focus_of(focus)
        )
        train = [train[i] for i in subset]
    held.mkdir()
    photos = ctx.output("frames")
    directory = ctx.work_dir / "capture-bundle"
    cameras = []
    for i in test:
        row = rows[i]
        depth = row["depth"]
        name = records["frames"][i]["name"]
        shutil.move(photos / name, held / name)
        for key in ("file", "confidence"):
            dest = held / depth[key]
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(directory / depth[key], dest)
        cameras.append({**row, "file": name})
    (held / "cameras.json").write_text(json.dumps(cameras))
    kept = []
    for index, i in enumerate(train):
        record = records["frames"][i]
        path = photos / record["name"]
        name = capture_bundle.frame_name(index, path.suffix)
        path.rename(photos / name)
        kept.append({**record, "name": name})
    for p in photos.iterdir():
        if p.name not in {record["name"] for record in kept}:
            p.unlink()
    records.update(
        arkit=arkit_ingest.renumber(rows, train),
        frames=kept,
        sourceIndices=[records["sourceIndices"][i] for i in train],
    )
    meta.write_text(json.dumps(records))


def region(row: Row, z: Array, focus: Row) -> Array:
    y, x = np.indices(z.shape)
    k = capture_bundle.matrix(row["intrinsics"], 3)
    xx = ((x + 0.5) * row["imageWidth"] / z.shape[1] - k[0, 2]) / k[0, 0]
    yy = ((y + 0.5) * row["imageHeight"] / z.shape[0] - k[1, 2]) / k[1, 1]
    camera = np.stack((xx * z, -yy * z, -z, np.ones_like(z)), axis=-1)
    world = camera @ capture_bundle.matrix(row["transform"], 4).T
    return np.asarray(np.linalg.norm(world[:, :, :3] - focus["center"], axis=2) <= focus["radiusM"])


def evaluate(ctx: StageContext, held: Path, focus: Row | None) -> Row:
    glb = sorted(ctx.output("real").glob("lod*.glb"))[-1]
    ctx.run(
        [
            "blender",
            "-b",
            "-t",
            "4",
            "--factory-startup",
            "--python-exit-code",
            "1",
            "-P",
            str(TOOLS / "mesh_holdout.py"),
            "--",
            str(glb),
            str(held),
            str(ctx.work_dir),
        ]
    )
    perceptual = runpy.run_path(str(TOOLS / "refine.py"))["perceptual"]()
    scores = []
    for i, row in enumerate(json.loads((held / "cameras.json").read_text())):
        d = row["depth"]
        w, h = d["width"], d["height"]
        sensor = phone_depth.metres(held / d["file"], w, h)
        confidence = np.frombuffer(
            phone_depth.plane(held / d["confidence"], w, h, confidence=True), dtype=np.uint8
        ).reshape(h, w)
        render = np.load(ctx.work_dir / f"{i}.npy")
        mask = region(row, sensor, focus) if focus else np.ones_like(sensor, dtype=bool)
        if not ((confidence >= 1) & mask & (sensor > 0)).any():
            continue
        mae, coverage = geometry(sensor, render, confidence * mask)
        with Image.open(ctx.work_dir / f"{i}.png") as out, Image.open(held / row["file"]) as photo:
            a, b = [
                np.array(im.convert("RGB").resize(out.size), np.float32) / 255
                for im in (photo, out)
            ]
            valid = np.array(Image.fromarray(mask).resize(out.size, Image.Resampling.NEAREST))
        mse = np.mean((a[valid] - b[valid]) ** 2)
        a[~valid] = b[~valid] = 0
        scores.append([-10 * np.log10(max(float(mse), 1e-12)), perceptual(a, b), mae, coverage])
    if not scores or not np.isfinite(scores).all():
        raise ValueError("no valid scores, choose a focus visible to the holdouts")
    return dict(
        zip(("psnr", "lpips", "mae", "coverage"), map(float, np.mean(scores, axis=0)), strict=True)
    )


def case(root: Path, shared: Path, level: str, path: str, focus: Row) -> Row:
    sphere = focus if level == "area" else None
    recipe = load_recipe("photo-mesh")
    if level != "auto":
        recipe = recipe.with_params(mesh_estimate.params(level, sphere))
    plan = plan_recipe(recipe)
    files = {"upload": shared / "upload"}
    store = LocalTransfer(shared / "cache")
    held = shared / "held" if path == "incremental" or level == "auto" else root / "held"
    for stage in plan.stages:
        if path == "incremental" and stage.id != "mesh":
            continue
        folder = root / stage.id
        for directory in ("work", "out", "checkpoint"):
            (folder / directory).mkdir(parents=True)
        settings: Row = dict(stage.params)
        if stage.id == "normalize":
            settings.update(max_frames=FRAMES)
            settings.pop("focus", None)
        if level == "auto" and stage.id == "mesh":
            settings["_mesh_source"] = "benchmark"
        if path == "incremental":
            entry = json.loads((shared / "entry.json").read_text())
            mesh_cache.restore(store, folder / "work", entry, level)
            settings.update(_reuse=entry, improve=level)
        ctx = StageContext(
            recipe.name,
            "bench",
            stage.id,
            stage.impl.name,
            settings,
            1,
            "l4",
            folder / "out",
            folder / "work",
            folder / "checkpoint",
            folder / "log",
            "bench",
            folder / "attempts.json",
            files,
            {a.name: a for a in stage.impl.produces},
        )
        if stage.id == "normalize":
            prepare(ctx, held, sphere)
        elif stage.id == "pose":
            arkit_ingest.pose(ctx)
        else:
            mesh_lods.build(ctx)
            if level == "auto":
                mesh_cache.quality(ctx.work_dir)
                shutil.copytree(files["poses"], ctx.work_dir / "poses")
                entry = mesh_cache.save(store, ctx.work_dir, "a" * 64, None, int(time.time()))
                (shared / "entry.json").write_text(json.dumps(entry))
            return evaluate(ctx, held, sphere)
        files.update({a.name: ctx.output(a.name) for a in stage.impl.produces})
    raise ValueError("missing mesh stage")


def remote_case(level: str, path: str, focus: Row) -> Row:
    import sys
    from pathlib import Path

    sys.path.insert(0, "/opt/pipeline")
    import mesh_benchmark

    with tempfile.TemporaryDirectory() as folder:
        result: Row = mesh_benchmark.case(Path(folder), Path("/bench"), level, path, focus)
        return result


def run(upload: Path, output: Path, focus: Row, smoke: bool) -> None:
    import modal

    here = Path(__file__).resolve().parent
    sys.path.insert(0, str(here.parents[1] / "infra/modal"))
    image = import_module("mesh_image").base.pip_install(
        "numpy==2.5.3",
        "pillow==13.0.0",
        "pyyaml==6.0.3",
        "imageio-ffmpeg==0.6.0",
        "pycolmap==4.2.0",
        "scipy==1.18.1",
        "plyfile==1.1.5",
    )
    for directory in (here, here.parent / "captures", TOOLS):
        image = image.add_local_dir(
            directory,
            "/opt/" + directory.name,
            ignore=["tests", ".venv", "__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache"],
        )
    cases = [("auto", "seed")] + [
        (level, path) for level in ("texture", "detail", "area") for path in ("incremental", "full")
    ]
    if smoke:
        cases = cases[:2]
    if TIMEOUT * len(cases) * HOURLY / 3600 >= 10:
        raise ValueError("benchmark exceeds L4 budget")
    rows = []
    archive, segments = capture_bundle.bundle_input(upload)
    with modal.Volume.ephemeral() as volume:
        with volume.batch_upload() as batch:
            batch.put_file(archive, "/upload/capture.hexcap")
            for p in segments:
                batch.put_file(p, "/upload/live/" + p.name)
        for level, path in cases:
            app = modal.App(f"mesh-bench-{level}-{path}")
            function = app.function(
                image=image,
                serialized=True,
                gpu="L4",
                cpu=(2, 4),
                memory=(16384, 16384),
                timeout=TIMEOUT,
                retries=0,
                max_containers=1,
                volumes={"/bench": volume},
            )(remote_case)
            with app.run():
                started = time.monotonic()
                result = function.remote(level, path, focus)
                rows.append(
                    dict(
                        level=level,
                        path=path,
                        app=app.app_id,
                        seconds=time.monotonic() - started,
                        **result,
                    )
                )
                output.write_text(json.dumps(rows, indent=2))
                sys.stdout.write(table(rows) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--capture", type=Path)
    parser.add_argument("--billing", type=Path)
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--focus", type=float, nargs=4)
    args = parser.parse_args()
    if args.capture:
        if not args.smoke and not args.focus:
            parser.error("supply --focus x y z radius in capture metres")
        coords = args.focus or [0, 0, 0, 1]
        focus = {"center": coords[:3], "radiusM": coords[3]}
        arkit_ingest.focus_of(focus)
        run(args.capture, args.output, focus, args.smoke)
    else:
        sys.stdout.write(table(json.loads(args.output.read_text()), args.billing) + "\n")


if __name__ == "__main__":
    main()
