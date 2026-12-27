"""Bake a read-only job catalog. The only input is the builder's training frames."""

import base64
import json
from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np

from agent.analysis_tools import training_cloud
from agent.geometry import Frame
from agent.rendering import encode_photo, photo
from agent.scene_parts import PHOTO_BUDGET, select_assets


def footprints(frames: list[Frame]) -> tuple[bytes, int]:
    """Bake fitted splats as opaque, two-sided quads facing the training cameras."""
    cloud = training_cloud(frames)
    count = len(cloud.means)
    if not count:
        return b"", 0
    # Three 1 MB files, two 48-byte triangles per splat. Fit sorts by cell.
    indices = np.linspace(0, count - 1, min(count, 3 * 10416), dtype=int)
    means = cloud.means[indices]
    normal = np.mean([f.pose[:3] for f in frames], axis=0) - means
    normal[np.linalg.norm(normal, axis=1) == 0] = [0, 0, 1]
    normal /= np.linalg.norm(normal, axis=1, keepdims=True)
    right = np.cross(normal, np.eye(3)[np.argmin(abs(normal), axis=1)])
    right /= np.linalg.norm(right, axis=1, keepdims=True)
    up = np.cross(normal, right)
    offsets = np.stack([-right - up, right - up, right + up, -right + up], axis=1)
    vertices = means[:, None, :] + offsets * cloud.scales[indices, None, :]
    records = np.empty((len(means), 6), dtype=[("point", "<3f"), ("rgba", "4u1")])
    records["point"] = vertices[:, [0, 1, 2, 0, 2, 3]]
    records["rgba"][:, :, :3] = np.rint(cloud.rgb[indices, None, :] * 255).clip(0, 255)
    records["rgba"][:, :, 3] = 255
    return records.tobytes(), count


def photo_catalog(frames: list[Frame]) -> tuple[dict, dict[str, bytes]]:
    """Keep the native RGB where it fits. Only reduce texture resolution, never depth."""
    files: dict[str, bytes] = {}
    photos = []
    # Keep room for edits. A builder may select a subset for a larger window.
    # Leave four object slots for additions. Account for the uncompressed
    # grid before sizing the texture, even for 160 x 120 observations.
    largest = max((f.depth.size for f in frames if f.depth is not None), default=0)
    limit = min(60, PHOTO_BUDGET // (3 * largest + 4096))
    budget = min(1_000_000, PHOTO_BUDGET // min(limit, max(1, len(frames))))
    for i, frame in enumerate(frames):
        if frame.depth is None or not len(photo(frame).faces):
            continue
        w, h = frame.image.shape[1::-1]
        current = frame
        data = encode_photo(current)
        native = data
        while len(data) > budget and min(current.image.shape[:2]) > 16:
            # Prefer integer texels per depth sample for lossless grid-aligned cuts.
            size = tuple(
                max(1, (n * 3 // 4 // step) * step if n * 3 // 4 >= step else n * 3 // 4)
                for n, step in zip(current.image.shape[1::-1], frame.depth.shape[::-1], strict=True)
            )
            image = cv2.resize(frame.image, size, interpolation=cv2.INTER_AREA)
            k = np.array(frame.k) * np.tile(np.divide(size, [w, h]), 2)
            current = replace(frame, image=image, k=tuple(k))
            data = encode_photo(current)
        name = f"photo_{i}.atx"
        files[name] = data
        entry = {
            "file": name,
            "ref": frame.ref,
            "size": current.image.shape[1::-1],
            "original": [w, h],
        }
        if current is not frame and len(native) <= 1_000_000:
            # A selected view can use the original texture even when a full window cannot.
            full = f"native_{i}.atx"
            files[full] = native
            entry["native"] = full
        photos.append(entry)
    return {"photo": photos, "splat": [], "limit": limit}, files


def default_photos(catalog: dict, files: dict[str, bytes]) -> list[dict]:
    """Renderer inputs for the unedited default import, independent of the proposal."""
    selected = select_assets(catalog["photo"], catalog["limit"], lambda name: len(files[name]))
    return [
        {
            "key": f"scan_{i}",
            "meshFormat": "photo-v1",
            "meshBase64": base64.b64encode(files[entry["file"]]).decode(),
        }
        for i, entry in selected
    ]


def prepare(frames: list[Frame], folder: Path) -> list[dict]:
    catalog, files = photo_catalog(frames)
    for name, data in files.items():
        (folder / name).write_bytes(data)
    baseline = default_photos(catalog, files)
    del files

    if any(f.depth is not None and np.any((f.depth >= 150) & (f.depth <= 10000)) for f in frames):
        raw, count = footprints(frames)
        catalog["fitted"] = count
        catalog["baked"] = len(raw) // 96
        chunk = 10416 * 96
        for i in range(0, len(raw), chunk):
            name = f"splat_{i // chunk}.tri"
            (folder / name).write_bytes(raw[i : i + chunk])
            catalog["splat"].append({"file": name})
    (folder / "index.json").write_text(json.dumps(catalog))
    return baseline
