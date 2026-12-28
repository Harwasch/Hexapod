"""Local training measurements only. Never send a camera or render to a service."""

import json
from pathlib import Path

import numpy as np
from PIL import Image

from agent import judge
from agent.rendering import geometry
from worldops.client import KitError, Row
from worldops.scene import candidate
from worldops.training import camera


def local_distance() -> judge.Distance | None:
    try:
        import lpips  # noqa: F401
        import torch
    except ImportError:
        return None
    # A stock LPIPS initialization otherwise downloads AlexNet on first use.
    weights = Path(torch.hub.get_dir()) / "checkpoints" / "alexnet-owt-7be5be79.pth"
    return judge.perceptual() if weights.is_file() else None


def check() -> Row:
    folder = Path("training")
    index = json.loads((folder / "index.json").read_bytes())
    objects = candidate()
    for obj in objects:
        obj.update(index["edits"].get(obj["key"], {}))
    scene = geometry(objects)
    distance = local_distance()
    scores = judge._Scores(evidence=False)
    out = folder / "checks"
    if folder.is_symlink() or out.is_symlink():
        raise KitError("checks must be a local directory")
    out.mkdir(exist_ok=True)
    for i, row in enumerate(index["frames"]):
        frame = camera(folder, row)
        if frame.depth is None or not frame.depth.any():
            raise KitError("Training frame has no supported depth")
        try:
            # _Scores requires a callback. Discard its LPIPS column when unavailable.
            image = scores.measure(scene, frame, distance or (lambda x, y: 0.0))
        except Exception:  # noqa: BLE001 - glcontext raises plain Exception on EGL failure.
            raise KitError(
                "Training render failed. Check OpenGL and local metric dependencies."
            ) from None
        path = out / f"{i:03}.png"
        if path.is_symlink():
            raise KitError("Invalid comparison path")
        Image.fromarray(np.hstack((frame.image, image))).save(path)
    if not scores.samples:
        raise KitError("No training frames")
    metrics = scores.result()["metrics"]
    if distance is None:
        metrics["lpips"] = None
    return {"training": len(scores.samples), "metrics": metrics, "comparisons": "training/checks/"}
