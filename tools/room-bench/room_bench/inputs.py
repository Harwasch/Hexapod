"""Read only manifest-listed simulated frames. Stage no links or extra source files."""

import json
import re
import shutil
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

import numpy as np
from agent.geometry import Frame
from agent.held_split import held
from agent.rendering import depth_errors, render

from . import views
from .model import Row, load_glb
from .views import local

__all__ = [
    "ORIGIN",
    "Route",
    "Session",
    "decode",
    "frames",
    "local",
    "manifest",
    "prepare",
    "require_depth",
]

Route = Literal["A", "C"]


ORIGIN: Row = {"simulated": True}


def require_depth(frame: Frame) -> None:
    if not frame.simulated:
        raise ValueError("simulated depth required")
    views.require_depth(frame)


def manifest(folder: Path) -> list[Row]:
    doc = json.loads(local(folder, "room.json").read_bytes())
    if not isinstance(doc, dict) or doc.get("simulated") is not True:
        raise ValueError("explicitly simulated rooms only")
    return views.frame_rows(doc)


def decode(row: Row, jpeg: bytes, depth: bytes) -> Frame:
    return replace(views.decode(row, jpeg, depth), simulated=True)


def frames(folder: Path) -> list[Frame]:
    # The host keeps provenance beside the staged directories. The reader
    # mounted in the builder gets only the camera data.
    staged = folder.name == "training" and (folder.parent / ".approved-training").is_file()
    rows = views.manifest(folder) if staged else manifest(folder)
    return [replace(frame, simulated=True) for frame in views.read_frames(folder, rows)]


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
        if folder == job.training:
            item["id"] = f"view-{index}"
        item.update(image=f"{index}.jpg", depth=f"{index}.{ext}")
        if ext == "raw":
            item.update(depthWidth=row["depthWidth"], depthHeight=row["depthHeight"])
        (folder / item["image"]).write_bytes(jpeg)
        (folder / item["depth"]).write_bytes(depth)
        sides[folder].append(item)
    for folder, items in sides.items():
        if not items:
            raise ValueError("split requires both training and judge frames")
        labels = ORIGIN if folder == job.judge else {}
        (folder / "room.json").write_text(json.dumps({**labels, "frames": items}))
    (dest / ".approved-training").touch(exist_ok=False)
    if route == "C":
        # A neutral scratch path also keeps the sibling package's host path
        # out of the builder's /proc/self/mountinfo.
        engine = Path(__file__).resolve().parents[2] / "sim/worldops_sim/scene.py"
        shutil.copyfile(engine, dest / "scene.py")
    if route == "C" and not without_drafts:
        drafts = source / "drafts"
        if drafts.is_symlink() or not drafts.is_dir():
            raise ValueError("route C requires drafts")
        out = job.training / "drafts"
        out.mkdir()
        paths = sorted(drafts.glob("*.glb"))
        taken = {p.name for p in paths}
        for i, path in enumerate(paths):
            data = local(drafts, path.name).read_bytes()
            load_glb(data).geometry()
            name = path.name
            if re.search("sim", name, re.IGNORECASE):
                name = f"draft-{i}.glb"
                while name in taken:
                    name = "_" + name
            (out / name).write_bytes(data)
        if not any(out.iterdir()):
            raise ValueError("route C requires drafts")
    return job
