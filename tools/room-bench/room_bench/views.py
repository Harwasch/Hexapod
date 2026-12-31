"""Read staged camera data. Only manifest-listed files are used."""

import io
import json
from pathlib import Path

import numpy as np
from agent.geometry import Frame
from agent.held_split import digest
from PIL import Image

from .model import Row

ORIGIN: Row = {}


def require_depth(frame: Frame) -> None:
    if frame.depth is None:
        raise ValueError("depth required")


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
    return frame_rows(doc)


def frame_rows(doc: Row) -> list[Row]:
    rows = doc.get("frames")
    if not isinstance(rows, list) or not rows:
        raise ValueError("expected camera frames")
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
    return Frame(row["id"], tuple(pose), k, rgb, mm, stored_digest=digest(jpeg))


def frames(folder: Path) -> list[Frame]:
    return read_frames(folder, manifest(folder))


def read_frames(folder: Path, rows: list[Row]) -> list[Frame]:
    return [
        decode(
            row,
            local(folder, row.get("image")).read_bytes(),
            local(folder, row.get("depth")).read_bytes(),
        )
        for row in rows
    ]
