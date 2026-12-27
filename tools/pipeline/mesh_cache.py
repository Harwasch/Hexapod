"""Immutable private mesh generations. Only a completed job makes a receipt readable.

The source identifies a capture and its revision and the automatic recipe, and starts with
the capture's ID, so that deleting a scan can find and delete everything kept for it.
Each group also includes the exact content hash (including image IDs, calibration and extrinsics).
Cold depth maps and original poses never make a round trip through the Fly worker.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import struct
import sys
import tempfile
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
import numpy.typing as npt
from PIL import Image

import sfm
from artifacts import dir_checksum
from recipe import Recipe

if TYPE_CHECKING:
    from cloud import Transfer
    from contracts import StageContext

TOOLS = ("colmap-pose-4.2", "ubuntu24.04-colmap", "openmvs-2.3.0-weighted-1", "gltfpack-1.3")
PREFIX = "mesh-cache/"
Receipt = dict[str, Any]


def digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def valid(receipt: Receipt, source: str, days: int, now: float) -> bool:
    return receipt.get("source") == source and 0 <= now - receipt["created"] < days * 86400


def plan(recipe: Recipe, params: dict[str, dict[str, Any]]) -> Recipe:
    if recipe.name != "photo-mesh" or not params.get("mesh", {}).get("_reuse"):
        return recipe
    mesh = next(s for s in recipe.stages if s.id == "mesh")
    return replace(recipe, inputs=(), stages=(replace(mesh, impl="refine_mesh_lods"),))


def visible_samples(path: Path) -> tuple[str, npt.NDArray[np.float32]]:
    """Backproject a sparse grid from OpenMVS HeaderDepthDataRaw in capture metres."""
    with path.open("rb") as f:
        magic, flags, _, _, _, w, h, _, _, length = struct.unpack("<2sBB4IffH", f.read(30))
        if magic != b"DR" or not flags & 1 or not 0 < w * h <= 8192**2:
            raise ValueError("invalid OpenMVS depth map")
        name = Path(f.read(length).decode()).name
        (count,) = struct.unpack("<I", f.read(4))
        f.seek(4 * count, 1)
        camera = np.fromfile(f, "<f8", 21)
        k, rotation = camera[:9].reshape(3, 3), camera[9:18].reshape(3, 3)
        stride = max(1, max(w, h) // 64)
        sample = np.fromfile(f, "<f4", w * h).reshape(h, w)[::stride, ::stride]
        y, x = np.nonzero(np.isfinite(sample) & (sample > 0))
        rays = np.column_stack((x * stride, y * stride, np.ones(len(x)))) @ np.linalg.inv(k).T
        return name, np.asarray(
            (rays * sample[y, x, None]) @ rotation + camera[18:], dtype=np.float32
        )


def quality(root: Path) -> None:
    """High frequency energy and fraction of features matched to the sparse model."""
    samples = dict(visible_samples(p) for p in root.glob("*.dmap"))
    np.savez(root / "visibility.npz", allow_pickle=False, **samples)
    views = {}
    for image in sfm.read_model(root / "sparse").images:
        with Image.open(root / "images" / image.name) as photo:
            gray = np.asarray(photo.convert("L"), dtype=np.float32)
        energy = sum(float(np.diff(gray, n=2, axis=i).var()) for i in (0, 1))
        views[image.name] = {
            "id": image.id,
            "sharpness": energy,
            "coverage": image.points3d / max(image.points2d, 1),
        }
    (root / "quality.json").write_text(json.dumps(views, sort_keys=True))


def _link(source: Path, target: Path) -> None:
    if source.is_dir():
        for p in source.iterdir():
            _link(p, target / p.name)
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.hardlink_to(source)


def save(
    transfer: Transfer, root: Path, source: str, previous: Receipt | None, now: int
) -> Receipt:
    receipt = dict(previous or {"source": source, "created": now})
    groups = {
        "surface": ["high.ply", "sparse", "dense.mvs", "neighbors.txt", "size.json"],
        "atlas": ["atlas.obj", "atlas.mtl", "atlas*.png", "atlas*.jpg"],
    }
    if previous is None:
        groups.update(
            core=["images", "quality.json", "visibility.npz"], cold=["poses", "dense.ply", "*.dmap"]
        )
        if (root / "revisit.json").exists():
            groups["cold"].append("revisit.json")
        receipt["frames"] = len(list((root / "images").glob("*")))
        if not any(root.glob("*.dmap")):
            raise ValueError("missing depth maps")
    for group, patterns in groups.items():
        with tempfile.TemporaryDirectory(dir=root) as folder:
            stage = Path(folder)
            for pattern in patterns:
                if "*" in pattern:
                    for p in root.glob(pattern):
                        _link(p, stage / p.name)
                else:
                    _link(root / pattern, stage / pattern)
            if group == "atlas" and not any(p.suffix in {".png", ".jpg"} for p in stage.iterdir()):
                raise ValueError("missing texture pages")
            checksum = dir_checksum(stage).split(":")[1]
            key = f"{PREFIX}{source}/{receipt['created']}/{group}/{checksum}"
            if key == receipt.get(group):
                continue
            receipt[group] = key
            inventory = {
                p.relative_to(stage).as_posix(): p.stat().st_size
                for p in stage.rglob("*")
                if p.is_file()
            }
            transfer.put(key + "/files", stage)
            index = stage / "index.json"
            index.write_text(json.dumps(inventory))
            transfer.put(key + "/index.json", index)
    return receipt


def required(receipt: Receipt, option: str) -> list[str]:
    keys = []
    for group in ("core", "surface", *(("atlas",) if option == "area" else ())):
        key = receipt[group]
        if (
            not re.fullmatch(
                r"mesh-cache/[a-f0-9]{32}-[a-f0-9]{64}/\d+/" + group + r"/[a-f0-9]{64}", key
            )
            or key.split("/")[1] != receipt["source"]
        ):
            raise ValueError("invalid mesh cache path")
        keys.append(key)
    return keys


def restore(transfer: Transfer, root: Path, receipt: Receipt, option: str) -> None:
    root.mkdir(exist_ok=True, parents=True)
    for key in required(receipt, option):
        with tempfile.TemporaryDirectory(dir=root) as folder:
            stage = Path(folder)
            transfer.get(key + "/files", stage)
            if dir_checksum(stage) != "sha256:" + key.split("/")[-1]:
                raise ValueError("mesh cache integrity check failed")
            for p in stage.iterdir():
                shutil.move(p, root / p.name)


def registration(ctx: StageContext) -> list[str] | None:
    """Opt-in registration evidence only. The parent scene remains immutable."""
    if not ctx.param("_reference"):
        return None
    import colmap4

    ref = ctx.work_dir / "reference"
    return colmap4.register_argv(
        sys.executable,
        reference_frames=ref / "images",
        reference_poses=ref / "sparse",
        frames=ctx.input("frames"),
        poses=ctx.input("poses"),
        work=ctx.work_dir / "registration",
        output=ctx.work_dir / "revisit.json",
        camera_model="PINHOLE",
        num_threads=4,
    )
