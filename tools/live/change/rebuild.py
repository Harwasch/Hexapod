"""Lease intersecting previews and apply only rigid, observed displacement."""

import base64
import gzip
from typing import Any

import numpy as np

from buildup.geometry import splat_tiles
from change.tiles import Tile

Row = dict[str, Any]


def intersects(bounds: list[float], old: np.ndarray) -> bool:
    return bool((bounds[:3] <= old[3:]).all() and (bounds[3:] >= old[:3]).all())


def moved_preview(data: bytes, before: Tile, after: Tile) -> tuple[bytes, list[float]] | None:
    """T2 SPZ v2. Preserve original coefficients, opacity, rotation and scale bytes."""
    columns = splat_tiles.unpack_spz(data)
    points = np.column_stack([columns[key] for key in "xyz"]).astype(float)
    changed = np.zeros(len(points), bool)
    for part in before.parts:
        # Expand by one fusion cell for measurement and quantization error.
        c, s = np.cos(part.yaw), np.sin(part.yaw)
        local = (points - part.center) @ np.array([[c, 0, -s], [0, 1, 0], [s, 0, c]])
        changed |= (abs(local) <= np.array(part.size) / 2 + 0.04).all(1)
    if not changed.any():
        return None
    points[changed] += np.subtract(after.parts[0].center, before.parts[0].center)
    raw = bytearray(gzip.decompress(data))
    if int.from_bytes(raw[4:8], "little") != 2:
        raise ValueError("Expected a v2 preview")
    fixed = np.rint(points[changed] * (1 << raw[13])).astype(np.int64)
    if (abs(fixed) >= 1 << 23).any():
        raise ValueError("Outside SPZ range")
    packed = np.frombuffer(raw, np.uint8, count=len(points) * 9, offset=16).reshape(-1, 3, 3)
    packed[changed] = (fixed[:, :, None] >> [0, 8, 16]) & 255
    bounds = np.r_[points.min(0), points.max(0)].tolist()
    return gzip.compress(raw, compresslevel=2, mtime=0), bounds


def move_instance(rows: list[Row], before: Tile, after: Tile, evidence: list[str]) -> Row | None:
    candidates = [
        e
        for e in rows
        if e["layer"].startswith("agent/")
        and not e["id"].startswith("agent:model:")
        and e["class"] == before.name
        and intersects(e["bounds"], before.bounds)
    ]
    if len(candidates) != 1:
        return None
    item = candidates[0]
    shift = np.subtract(after.parts[0].center, before.parts[0].center)
    return {
        **item,
        "pose": [*np.add(item["pose"][:3], shift).tolist(), *item["pose"][3:]],
        "bounds": np.add(item["bounds"], np.tile(shift, 2)).tolist(),
        "provenance": "inferred",
        "evidenceRefs": [*item["evidenceRefs"], *evidence],
    }


def conditional(item: Row, blob: bytes | None = None) -> Row:
    keys = ("id", "class", "layer", "pose", "bounds", "provenance", "evidenceRefs")
    op: Row = {
        "op": "upsert",
        "element": {k: item[k] for k in keys},
        "expectedVersion": item["version"],
    }
    if blob is not None:
        op["previewBase64"] = base64.b64encode(blob).decode()
    return op


def displacement(event: Row) -> tuple[Tile, Tile]:
    payload = event["payload"]
    return Tile.read(payload["previous"]), Tile.read(payload["current"])
