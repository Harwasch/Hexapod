"""The API's judge call (MCP `propose_model`): plain values in, plain values out.

The API holds the model and the frames, so it sends each keyframe's stored bytes with its
pose, and gets back measurements plus two kinds of picture:

- `renders`: held photo and candidate render pairs, full size. The API shows them to the
  place's owner only.
- `overlays` and `regions`: what the builder may see. A builder can propose anything, an
  empty model included, and its error map is then the held photo itself. So a map is
  16 x 12 cells in 8 grey levels: where the model is wrong, never what the camera saw.
"""

import base64
import io
from typing import Any

import cv2
import numpy as np
from PIL import Image

from agent.evidence import Row, decode
from agent.geometry import Frame
from agent.judge import Distance, evaluate
from agent.rendering import depth_errors
from agent.vision import jpeg

CELLS = (16, 12)
WORST = 3
#: A depth error this large, or a full-scale colour error, is a white cell.
DEPTH_MM = 500.0


def frames(rows: list[Row]) -> list[Frame]:
    out = []
    for row in rows:
        frame = decode(
            {"id": row["id"], "pose": row["pose"], "evidenceRefs": [row["id"]]}, row["pixels"]
        )
        if frame.depth is None or not np.count_nonzero(frame.depth):
            raise ValueError("A keyframe has no depth")
        out.append(frame)
    return out


def error_map(frame: Frame, image: np.ndarray, depth: np.ndarray) -> np.ndarray:
    """0-1 per cell: the worse of the colour and the depth error."""
    colour = np.abs(frame.image.astype("f4") - image.astype("f4")).mean(2) / 255
    metric = np.nan_to_num(depth_errors(frame, depth)).clip(0, DEPTH_MM).astype("f4") / DEPTH_MM
    cells = [cv2.resize(x, CELLS, interpolation=cv2.INTER_AREA) for x in (colour, metric)]
    return np.maximum(*cells).clip(0, 1)


def region(frame: Frame, image: np.ndarray, depth: np.ndarray, cells: np.ndarray) -> Row | None:
    """The place-frame box of the surface around the camera's worst cell."""
    if frame.depth is None:
        return None
    x, y = np.unravel_index(int(cells.argmax()), cells.shape)[::-1]
    h, w = frame.depth.shape
    v, u = np.mgrid[0:h, 0:w]
    near = (abs(u * CELLS[0] // w - x) <= 1) & (abs(v * CELLS[1] // h - y) <= 1)
    if not (near & (frame.depth > 0)).any():
        return None
    points = Frame(frame.ref, frame.pose, frame.k, frame.image, frame.depth * near).points()
    height, width = frame.image.shape[:2]
    tall = slice(max(0, y - 1) * height // CELLS[1], (y + 2) * height // CELLS[1])
    wide = slice(max(0, x - 1) * width // CELLS[0], (x + 2) * width // CELLS[0])
    a, b = (i[tall, wide].astype("f4") / 255 for i in (frame.image, image))
    mse = float(np.mean((a - b) ** 2))
    error = depth_errors(frame, depth)[tall, wide]
    return {
        "bounds": [*points.min(0).tolist(), *points.max(0).tolist()],
        "psnr": min(120.0, float(-10 * np.log10(mse))) if mse else 120.0,
        "depth_mm": float(np.nanmean(error)) if np.isfinite(error).any() else 0.0,
    }


def png(cells: np.ndarray) -> bytes:
    out = io.BytesIO()
    grey = (np.floor(cells * 7.999) * 36).astype("uint8")
    Image.fromarray(grey, "L").save(out, "PNG")
    return out.getvalue()


def judge(data: Row, distance: Distance | None = None) -> Row:
    """`data`: train and held rows {id, pose, pixels}, and the old and new objects."""
    worst: list[tuple[float, Row]] = []

    def seen(frame: Frame, image: np.ndarray, depth: np.ndarray, metrics: dict[str, Any]) -> None:
        if len(worst) == WORST and metrics["lpips"] <= worst[-1][0]:
            return
        cells = error_map(frame, image, depth)
        found = region(frame, image, depth, cells)
        view = {
            "ref": frame.ref,
            "photo": base64.b64decode(jpeg(frame.image)),
            "render": base64.b64decode(jpeg(image)),
            "overlay": png(cells),
            "region": found and {**found, "lpips": metrics["lpips"]},
        }
        worst.append((metrics["lpips"], view))
        worst.sort(key=lambda entry: -entry[0])
        del worst[WORST:]

    result = evaluate(
        frames(data["train"]), frames(data["held"]), data["old"], data["new"], distance, seen
    )
    views = [view for _, view in worst]
    return {
        **{key: result[key] for key in ("before", "score", "samples")},
        "renders": [{key: view[key] for key in ("ref", "photo", "render")} for view in views],
        "overlays": [view["overlay"] for view in views],
        "regions": [
            {**view["region"], "overlay": i} for i, view in enumerate(views) if view["region"]
        ],
    }
