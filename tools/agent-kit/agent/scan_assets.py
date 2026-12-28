"""Bake a read-only job catalog. The only input is the builder's training frames."""

import base64
from dataclasses import replace

import cv2
import numpy as np

from agent.geometry import Frame
from agent.rendering import encode_photo, photo
from agent.scene_parts import PHOTO_BUDGET, select_assets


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
