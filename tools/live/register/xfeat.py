"""CPU-only Kornia XFeat export. The worker never downloads or unpickles a model."""

import hashlib
from pathlib import Path

import cv2
import numpy as np

REVISION = "1296058905af4117b33e252336f4efa6c01b5beb"
GRAPH = "xfeat_backbone.onnx"
FILES = {
    GRAPH: (187433, "86d7d549b380405f208933efb5202e1584d9762f3a72e06e7ed81ca1436972e0"),
    GRAPH + ".data": (2632324, "d4498528d37bf7c737cce9c135f9b0340d828bab7dc808339e50553ac8c1b7d9"),
}


def verified(folder: Path) -> Path:
    for name, (size, digest) in FILES.items():
        path = folder / name
        if path.stat().st_size != size or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError("Unexpected XFeat model")
    return folder / GRAPH


class XFeat:
    def __init__(self, folder: Path):
        import onnxruntime as ort  # type: ignore[import-untyped]

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = opts.inter_op_num_threads = 1
        self.net = ort.InferenceSession(
            str(verified(folder)), opts, providers=["CPUExecutionProvider"]
        )

    def __call__(self, luma: np.ndarray, mask: np.ndarray | None) -> tuple[np.ndarray, np.ndarray]:
        h, w = luma.shape
        padded = cv2.copyMakeBorder(luma, 0, -h % 32, 0, -w % 32, cv2.BORDER_REFLECT)
        tensor = np.tile(padded.astype(np.float32) / 255, (1, 3, 1, 1))
        desc, heat, reliability = self.net.run(None, {"image": tensor})
        peaks = np.asarray(heat)[0, 0, :h, :w]
        keep = (peaks > 0.05) & (peaks == cv2.dilate(peaks, np.ones((5, 5), np.uint8)))
        if mask is not None:
            keep &= mask > 0
        y, x = np.nonzero(keep)
        if not len(x):
            return np.empty((0, 2)), np.empty((0, 64), np.float32)
        order = np.argsort(-(peaks[y, x] * np.asarray(reliability)[0, 0, y, x]))[:1800]
        xy = np.column_stack((x[order], y[order])).astype(float)
        grid = (
            xy / (np.array(padded.shape[::-1]) - 1) * np.array(padded.shape[::-1]) / 8 - 0.5
        ).astype(np.float32)
        # Bicubic interpolation in descriptor space followed by unit normalization.
        dense = np.asarray(desc)[0].transpose(1, 2, 0)
        feats = np.column_stack(
            [
                cv2.remap(dense[:, :, i : i + 4], grid[:, None], None, cv2.INTER_CUBIC)[:, 0]
                for i in range(0, 64, 4)
            ]
        )
        return xy, feats / np.maximum(1e-8, np.linalg.norm(feats, axis=1, keepdims=True))


def mutual(reference: np.ndarray, query: np.ndarray) -> dict[int, int]:
    """One reciprocal match per unit descriptor with cosine similarity at least 0.82."""
    similarity = reference @ query.T
    nearest = similarity.argmax(axis=1)
    reverse = similarity.argmax(axis=0)
    return {
        int(i): j for j, i in enumerate(nearest) if reverse[i] == j and similarity[j, i] >= 0.82
    }


def to_native(xy: np.ndarray, native: tuple[int, int], reduced: tuple[int, int]) -> np.ndarray:
    """Transfer pixel centres back to the native depth projection."""
    return (xy + 0.5) * (np.asarray(native) / reduced) - 0.5


class WideXFeat(XFeat):
    """Experimental. Only rescale the higher-resolution phone input."""

    def phone(self, luma: np.ndarray, mask: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        h, w = luma.shape
        if max(w, h) <= 640:
            return self(luma, mask)
        scale = 480 / max(w, h)
        size = (max(1, round(w * scale)), max(1, round(h * scale)))
        small = cv2.resize(luma, size, interpolation=cv2.INTER_AREA)
        xy, desc = self(small, cv2.resize(mask, size, interpolation=cv2.INTER_NEAREST_EXACT))
        return to_native(xy, (w, h), size), desc
