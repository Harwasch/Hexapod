"""Read local, unpacked capture and scene exports. Never follow scene URLs."""

from __future__ import annotations

import base64
import json
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from protocol import Packet

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "pipeline"))
import phone_depth  # type: ignore[import-not-found]

Geometry = tuple[np.ndarray, np.ndarray]
Change = tuple[float, str, Geometry | None, int]


@dataclass
class Frame:
    time: float
    pose: np.ndarray
    k: np.ndarray
    root: Path
    depth: dict

    def planes(self) -> tuple[np.ndarray, np.ndarray]:
        ref = self.depth
        w, h = ref["width"], ref["height"]
        for field in ("file", "confidence"):
            name = ref[field]
            if Path(name).name != name or (self.root / name).is_symlink():
                raise ValueError("expected local raster")
        z = phone_depth.metres(self.root / ref["file"], w, h)
        raw = phone_depth.plane(self.root / ref["confidence"], w, h, confidence=True)
        return np.where((z > 0) & (z < 65.535), z, 0), np.frombuffer(raw, np.uint8).reshape(h, w)

    def read(self, width: int | None, confident: bool) -> np.ndarray:
        z, conf = self.planes()
        valid = conf == 2 if confident else z > 0
        # RoomPreview.swift uses pixel centres and truncates mm toward zero.
        mm = (np.where(valid, z, 0) * 1000).astype(np.uint16)
        if width is None:
            return mm
        return nearest(mm, width)


def nearest(mm: np.ndarray, width: int) -> np.ndarray:
    """Nearest pixel centres, with ties going to the larger index."""
    h, w = mm.shape
    height = width * 3 // 4
    y = (2 * np.arange(height) + 1) * h // (2 * height)
    x = (2 * np.arange(width) + 1) * w // (2 * width)
    return mm[np.ix_(y, x)]


def frames(root: Path) -> list[Frame]:
    result = []
    with (root / "frames.jsonl").open() as stream:
        for line in stream:
            row = json.loads(line)
            if not row.get("depth") or row["trackingState"] != "normal":
                continue
            transform = np.asarray(row["transform"]).reshape(4, 4)
            pose = np.r_[transform[:3, 3], Rotation.from_matrix(transform[:3, :3]).as_quat()]
            k = np.asarray(row["intrinsics"]).reshape(3, 3)
            w, h = row["imageWidth"], row["imageHeight"]
            result.append(
                Frame(
                    row["timestamp"],
                    pose,
                    np.array([k[0, 0] / w, k[1, 1] / h, k[0, 2] / w, k[1, 2] / h]),
                    root,
                    row["depth"],
                )
            )
    if len(result) < 2:
        raise ValueError("need two or more normally tracked depth frames")
    return result


def sample(log: list[Frame], hz: int) -> Iterator[Frame]:
    # First frame on/after each tick. Missing ticks do not duplicate observations.
    tick = 0
    for f in log:
        now = int((f.time - log[0].time) * hz + 1e-7)
        if now >= tick:
            yield f
            tick = now + 1


def batches(path: Path, alignment: np.ndarray, sensor: str | None) -> Iterator[Change]:
    """Snapshot heads, or ordered MeshArchive writes. Pull scene into capture space."""
    if path.suffix == ".jsonl":
        rows = [json.loads(line) for line in path.read_text().splitlines()]
    else:
        data = json.loads(path.read_text())
        rows = data["elements"] if isinstance(data, dict) else data
    events: list[tuple[int | None, str, Geometry | None, int]] = []
    for row in rows:
        item = row.get("element", row)
        key = item.get("id", "")
        if not key.startswith("mesh:") or (sensor and key.split(":")[1] != sensor):
            continue
        if row.get("op") == "remove":
            events.append((item.get("deviceMs"), key, None, 14))
            continue
        if item.get("layer") != "mesh" or item.get("class") != "chunk":
            continue
        raw = (
            base64.b64decode(row["previewBase64"], validate=True)
            if "previewBase64" in row
            else (path.parent / "previews" / str(int(item["version"]))).read_bytes()
        )
        packet = Packet.decode(raw)
        if packet.kind not in ("add", "update") or packet.anchor != int(key.split(":")[-1]):
            raise ValueError("wrong mesh preview")
        xyz = np.asarray(packet.values).reshape(-1, 3)
        v = ((xyz - alignment[:3]) @ Rotation.from_quat(alignment[3:]).as_matrix()).astype("f")
        faces = np.asarray(packet.indices, np.int32).reshape(-1, 3)
        events.append((packet.ms, key, (v, faces), len(raw)))
    start = min((ms for ms, *_ in events if ms is not None), default=0)
    last = start
    for ms, key, mesh, size in events:
        if ms is not None:
            last = ms
        yield (last - start) / 1000, key, mesh, size


def ply(data: bytes) -> Geometry:
    """LiveSplat ScanMesh.encoded(), including the per-face classification byte."""
    header, sep, body = data.partition(b"end_header\n")
    lines = header.decode().splitlines()
    if not sep or lines[1] != "format binary_little_endian 1.0":
        raise ValueError("expected binary ScanMesh")
    n, m = int(lines[2].split()[-1]), int(lines[6].split()[-1])
    if n < 0 or m < 0 or len(body) != 12 * n + 14 * m:
        raise ValueError("invalid ScanMesh length")
    xyz = np.frombuffer(body, "<f4", 3 * n).reshape(-1, 3)
    faces = np.frombuffer(
        body, [("count", "u1"), ("indices", "<u4", 3), ("label", "u1")], m, 12 * n
    )
    if (faces["count"] != 3).any() or (faces["indices"] >= n).any():
        raise ValueError("invalid ScanMesh triangles")
    return xyz, faces["indices"].astype(np.int32)


def anchors(root: Path) -> Iterator[Change]:
    """Replay SessionJournal spans in commit order, including pose-only changes."""
    poses: dict[str, dict] = {}
    meshes: dict[str, Geometry] = {}
    journal = root / "session.jsonl"
    if journal.exists():
        with journal.open() as stream, (root / "session.bin").open("rb") as binary:
            start = None
            for line in stream:
                record = json.loads(line)
                event = record["event"]
                if "mesh" not in event and "anchors" not in event:
                    continue
                payload = event.get("mesh") or event["anchors"]
                if start is None:
                    start = payload["time"]
                t = record.get("elapsed", payload["time"] - start)
                if "anchors" in event:
                    changed = payload["changed"]
                    # JSONEncoder encodes a UUID-keyed dictionary as alternating
                    # keys and values; some exports turn this into an object.
                    if isinstance(changed, list):
                        changed = dict(zip(changed[::2], changed[1::2], strict=True))
                    poses.update(changed)
                    for key in payload["removed"]:
                        poses.pop(key, None)
                        if meshes.pop(key, None) is not None:
                            yield t, key, None, 14
                    keys = list(changed)
                else:
                    span = payload["ply"]
                    binary.seek(span["offset"])
                    key = payload["anchor"]
                    meshes[key] = ply(binary.read(span["bytes"]))
                    keys = [key]
                for key in keys:
                    if key in meshes and key in poses:
                        v, f = meshes[key]
                        p = poses[key]
                        xyz = (v @ np.array([p["x"], p["y"], p["z"]]) + p["origin"]).astype("f")
                        yield t, key, (xyz, f), 22 + 12 * len(v) + 6 * len(f)
