"""Read only manifest-listed simulated frames. Stage no links or extra source files."""

import io
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import numpy as np
from agent.geometry import Frame
from agent.held_split import digest, held
from agent.rendering import depth_errors, render
from PIL import Image

from .model import Row, load_glb

Route = Literal["A", "C"]


def local(root: Path, name: object) -> Path:
    if not isinstance(name, str) or not name or Path(name).is_absolute():
        raise ValueError("expected local file")
    path = root
    for part in Path(name).parts:
        path /= part
        if part == ".." or path.is_symlink():
            raise ValueError("unsafe input path")
    if not path.is_file():
        raise ValueError(f"missing file: {name}")
    return path


def manifest(folder: Path) -> list[Row]:
    doc = json.loads(local(folder, "room.json").read_bytes())
    if not isinstance(doc, dict) or doc.get("simulated") is not True:
        raise ValueError("explicitly simulated rooms only")
    rows = doc.get("frames")
    if not isinstance(rows, list) or not rows:
        raise ValueError("expected simulated frames")
    ids = set()
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"]:
            raise ValueError("missing frame id")
        if row["id"] in ids:
            raise ValueError("duplicate frame id")
        ids.add(row["id"])
    return rows


def decode(row: Row, jpeg: bytes, depth: bytes) -> Frame:
    pose = row.get("pose")
    k = tuple(row.get(key, float("nan")) for key in ("fx", "fy", "cx", "cy"))
    if (
        not isinstance(pose, list)
        or len(pose) != 7
        or not all(type(n) in (int, float) and np.isfinite(n) for n in (*pose, *k))
        or not np.isclose(np.linalg.norm(pose[3:]), 1)
        or min(k[:2]) <= 0
    ):
        raise ValueError("invalid camera pose or intrinsics")
    with Image.open(io.BytesIO(jpeg), formats=["JPEG"]) as image:
        rgb = np.asarray(image.convert("RGB"))
    if row["depth"].lower().endswith(".png"):
        with Image.open(io.BytesIO(depth), formats=["PNG"]) as image:
            mm = np.asarray(image)
            if mm.ndim != 2 or mm.dtype != np.uint16:
                raise ValueError("expected uint16 PNG")
    else:
        w, h = row.get("depthWidth"), row.get("depthHeight")
        if type(w) is not int or type(h) is not int or min(w, h) <= 0 or len(depth) != 2 * w * h:
            raise ValueError("raw depth requires matching depthWidth and depthHeight")
        mm = np.frombuffer(depth, "<u2").reshape(h, w)
    if not mm.any():
        raise ValueError("no valid depth")
    return Frame(row["id"], tuple(pose), k, rgb, mm, simulated=True, stored_digest=digest(jpeg))


def frames(folder: Path) -> list[Frame]:
    return [
        decode(
            row,
            local(folder, row.get("image")).read_bytes(),
            local(folder, row.get("depth")).read_bytes(),
        )
        for row in manifest(folder)
    ]


@dataclass(frozen=True)
class Session:
    route: Route
    training: Path
    judge: Path
    work: Path


def prepare(source: Path, dest: Path, route: Route, *, without_drafts: bool = False) -> Session:
    if route not in ("A", "C") or (route == "A" and without_drafts):
        raise ValueError("expected route A or C")
    rows = manifest(source)
    scan = local(source, "scan.glb").read_bytes()
    geometry = load_glb(scan).geometry()
    dest.mkdir(mode=0o700)
    job = Session(route, dest / "training", dest / "judge", dest / "work")
    job.work.mkdir()
    sides: dict[Path, list[Row]] = {job.training: [], job.judge: []}
    for folder in sides:
        folder.mkdir()
        (folder / "scan.glb").write_bytes(scan)
    for row in rows:
        jpeg = local(source, row.get("image")).read_bytes()
        depth = local(source, row.get("depth")).read_bytes()
        frame = decode(row, jpeg, depth)
        _, measured = render(geometry, frame)
        median = float(np.nanmedian(depth_errors(frame, measured)))
        if not np.isfinite(median) or median > 100:
            raise ValueError(f"{frame.ref}: median depth difference {median:g} mm exceeds 100 mm")
        folder = job.judge if held(frame.stored_digest) else job.training
        index = len(sides[folder])
        ext = "png" if row["depth"].lower().endswith(".png") else "raw"
        item = {k: row[k] for k in ("id", "pose", "fx", "fy", "cx", "cy")}
        item.update(image=f"{index}.jpg", depth=f"{index}.{ext}")
        if ext == "raw":
            item.update(depthWidth=row["depthWidth"], depthHeight=row["depthHeight"])
        (folder / item["image"]).write_bytes(jpeg)
        (folder / item["depth"]).write_bytes(depth)
        sides[folder].append(item)
    for folder, items in sides.items():
        if not items:
            raise ValueError("split requires both training and judge frames")
        (folder / "room.json").write_text(json.dumps({"simulated": True, "frames": items}))
    if route == "C" and not without_drafts:
        drafts = source / "drafts"
        if drafts.is_symlink() or not drafts.is_dir():
            raise ValueError("route C requires drafts")
        out = job.training / "drafts"
        out.mkdir()
        for path in drafts.glob("*.glb"):
            data = local(drafts, path.name).read_bytes()
            load_glb(data).geometry()
            (out / path.name).write_bytes(data)
        if not any(out.iterdir()):
            raise ValueError("route C requires drafts")
    return job
