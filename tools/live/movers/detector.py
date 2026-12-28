"""CPU RF-DETR. Only the audited Apache-2.0 exports listed here may run."""

import hashlib
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.request import urlopen

import cv2
import numpy as np


def model_dir() -> Path:
    return Path(os.getenv("LIVE_PEOPLE_MODELS") or "~/.cache/worldops/models").expanduser()


@dataclass(frozen=True)
class Export:
    revision: str
    sha256: str
    size: int
    side: int


# Model cards https://huggingface.co/onnx-community/rfdetr_{nano,small,medium}-ONNX
# FP32 onnx/model.onnx only. Digest and byte count from each revision's LFS pointer.
EXPORTS = {
    "nano": Export(
        "eae21cee0687a91bcf9fa071605c48d7705d2d91",
        "9cbac6b11ce34a03034e4d5a24cfac5f18632fd6761d1311dd640232088d7fee",
        108074865,
        384,
    ),
    "small": Export(
        "63463b68b200177d1fea7015f11f3cebb0ba4eeb",
        "121cc1476a7b69d865ca4bdc2bca59a3239020d227e4c3f35a811bef81aeb7f1",
        114680416,
        512,
    ),
    "medium": Export(
        "8553cefdd984bbaeb9d9ca8743d6a6a1c3e29dce",
        "768928acf337ac86d069c9d55a929e11e563c1e1d272a3ffc9366248d66b2654",
        121015411,
        576,
    ),
}


def weights(name: str, folder: Path | None = None) -> Path:
    spec = EXPORTS[name]
    if folder is None:
        folder = model_dir()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.onnx"
    if not path.exists():
        if shutil.disk_usage(folder).free < 2 * 1024**3 + spec.size:
            raise OSError("Insufficient model cache space")
        url = f"https://huggingface.co/onnx-community/rfdetr_{name}-ONNX/resolve/{spec.revision}/onnx/model.onnx"
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            partial = Path(tmp) / path.name
            with urlopen(url, timeout=30) as response, partial.open("wb") as out:
                while part := response.read(1024 * 1024):
                    if out.tell() + len(part) > spec.size:
                        raise ValueError("Oversized model")
                    out.write(part)
            verify(partial, spec)
            partial.replace(path)
    else:
        verify(path, spec)
    return path


def verify(path: Path, spec: Export) -> None:
    with path.open("rb") as f:
        if (
            path.stat().st_size != spec.size
            or hashlib.file_digest(f, "sha256").hexdigest() != spec.sha256
        ):
            raise ValueError("RF-DETR digest mismatch")


@dataclass(frozen=True)
class Detection:
    kind: str
    left: float
    top: float
    right: float
    bottom: float


def decode(boxes: np.ndarray, logits: np.ndarray) -> list[Detection]:
    """COCO sparse ids, sigmoid scores and normalized centre/size boxes."""
    labels = {1: "person", 17: "pet", 18: "pet", 72: "screen", 73: "screen"}
    scores = 1 / (1 + np.exp(-logits.max(axis=1)))
    found = []
    for i in np.argsort(-scores):
        kind = labels.get(int(logits[i].argmax()))
        if not kind or scores[i] < 0.20:
            continue
        x, y, w, h = boxes[i].tolist()
        l, t, r, b = (
            max(0.0, x - w / 2),
            max(0.0, y - h / 2),
            min(1.0, x + w / 2),
            min(1.0, y + h / 2),
        )
        if r > l and b > t:
            found.append(Detection(kind, l, t, r, b))
    screens = [d for d in found if d.kind == "screen"]
    return [
        d
        for d in found
        if d.kind != "screen"
        and not any(
            s.left <= d.left and d.right <= s.right and s.top <= d.top and d.bottom <= s.bottom
            for s in screens
        )
    ][:16]


class Detector:
    def __init__(self, name: str = "nano", threads: int = 2):
        import onnxruntime as ort  # type: ignore[import-untyped]

        self.side = EXPORTS[name].side
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.session = ort.InferenceSession(
            str(weights(name)), options, providers=["CPUExecutionProvider"]
        )

    def __call__(self, rgb: np.ndarray) -> list[Detection]:
        # pixel_values goes directly into the patch convolution. The exported
        # processor lists ImageNet statistics but disables normalization.
        image = cv2.resize(rgb, (self.side, self.side)).astype(np.float32)
        image /= 255
        image -= np.array([0.485, 0.456, 0.406], np.float32)
        image /= np.array([0.229, 0.224, 0.225], np.float32)
        boxes, logits = self.session.run(
            ["pred_boxes", "logits"], {"pixel_values": image.transpose(2, 0, 1)[None]}
        )
        return decode(boxes[0], logits[0])
