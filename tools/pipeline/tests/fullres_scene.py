"""A synthetic phone scan as the app records it: HEVC with a 90-degree display matrix.

The camera slides along +X looking down -Z at a flat wall 2 m away. Every frame is the
same sensor-space picture in full-range BT.601: a blue band along the sensor's top edge,
red on the left half, near-white (Y 250, above video range's 235) on the right. A
decoder that autorotates puts the band on a side; one that reads the planes as video
range clips the right half and boosts the red. Used by tests and by the end-to-end check
(`scripts/fullres_e2e.py`).
"""

from __future__ import annotations

import json
import subprocess
import tarfile
from pathlib import Path
from typing import Any

import numpy as np

import video

#: Sensor-space RGB of the three regions, chosen inside the full-range gamut.
RED = (220, 40, 40)
BLUE = (30, 60, 210)
WHITE = (250, 250, 250)


def ycbcr(rgb: tuple[int, int, int]) -> tuple[int, int, int]:
    """Full-range BT.601 (JPEG) code values."""
    r, g, b = rgb
    y = 0.299 * r + 0.587 * g + 0.114 * b
    cb = 128 + (b - y) / 1.772
    cr = 128 + (r - y) / 1.402
    return round(y), round(cb), round(cr)


def picture(width: int, height: int, index: int) -> bytes:
    """One yuv420p frame. A moving texture on the red half keeps frames distinct."""
    y = np.empty((height, width), np.uint8)
    cb = np.empty((height // 2, width // 2), np.uint8)
    cr = np.empty((height // 2, width // 2), np.uint8)
    band = height // 4
    for (top, bottom, left, right), colour in (
        ((0, height, 0, width // 2), RED),
        ((0, height, width // 2, width), WHITE),
        ((0, band, 0, width), BLUE),
    ):
        yy, uu, vv = ycbcr(colour)
        y[top:bottom, left:right] = yy
        cb[top // 2 : bottom // 2, left // 2 : right // 2] = uu
        cr[top // 2 : bottom // 2, left // 2 : right // 2] = vv
    # Sharpness varies frame to frame: a fine checker on odd frames only.
    if index % 2:
        tile = max(2, width // 160)
        rows = (np.arange(band, height)[:, None] // tile + np.arange(width // 2)[None] // tile) % 2
        y[band:, : width // 2] = np.where(rows == 1, y[band, 0] + 12, y[band, 0])
    return y.tobytes() + cb.tobytes() + cr.tobytes()


def encode(path: Path, width: int, height: int, frames: int, fps: int, rotation: int) -> None:
    raw = path.with_suffix(".raw.mov")
    with subprocess.Popen(
        [
            video.ffmpeg_exe(),
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "yuv420p",
            "-color_range",
            "pc",
            "-s",
            f"{width}x{height}",
            "-r",
            str(fps),
            "-i",
            "-",
            "-c:v",
            "libx265",
            "-x265-params",
            "log-level=error:range=full:keyint=15",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-color_range",
            "pc",
            "-tag:v",
            "hvc1",
            str(raw),
        ],
        stdin=subprocess.PIPE,
    ) as process:
        assert process.stdin is not None
        for index in range(frames):
            process.stdin.write(picture(width, height, index))
        process.stdin.close()
        assert process.wait() == 0
    # The display matrix the app's AVAssetWriterInput.transform (pi/2) writes.
    subprocess.run(
        [
            video.ffmpeg_exe(),
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-display_rotation",
            str(rotation),
            "-i",
            str(raw),
            "-c",
            "copy",
            str(path),
        ],
        check=True,
    )
    raw.unlink()


def make_scan(
    root: Path,
    *,
    width: int = 320,
    height: int = 180,
    frames: int = 30,
    fps: int = 15,
    step_m: float = 0.06,
    depth_size: tuple[int, int] = (256, 192),
    rotation: int = -90,
    yaw_deg: float = 0.0,
) -> list[dict[str, Any]]:
    """Write an unpacked v1 bundle in `root` and return its frame log."""
    root.mkdir(parents=True)
    encode(root / "rgb.mov", width, height, frames, fps, rotation)
    dw, dh = depth_size
    focal = 0.78 * width
    records = []
    for index in range(frames):
        transform = np.eye(4)
        angle = np.radians(index * yaw_deg)
        transform[:3, :3] = [
            [np.cos(angle), 0, np.sin(angle)],
            [0, 1, 0],
            [-np.sin(angle), 0, np.cos(angle)],
        ]
        transform[0, 3] = index * step_m
        depth = f"depth_{index:08d}"
        (root / f"{depth}.f16").write_bytes(np.full(dw * dh, 2.0, "<f2").tobytes())
        (root / f"{depth}.u8").write_bytes(np.full(dw * dh, 2, np.uint8).tobytes())
        records.append(
            {
                "index": index,
                "timestamp": index / fps,
                "transform": transform.ravel().tolist(),
                "intrinsics": [focal, 0, width / 2, 0, focal, height / 2, 0, 0, 1],
                "imageWidth": width,
                "imageHeight": height,
                "trackingState": "normal",
                "depth": {
                    "file": f"{depth}.f16",
                    "confidence": f"{depth}.u8",
                    "width": dw,
                    "height": dh,
                },
            }
        )
    (root / "frames.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records))
    manifest = {
        "version": 1,
        "format": "hex-capture",
        "device": "synthetic",
        "startedAt": "2026-12-23T10:00:00Z",
        "video": "rgb.mov",
        "frameLog": "frames.jsonl",
        "frameCount": frames,
        "depthFrameCount": frames,
        "smoothedDepthFrameCount": 0,
        "files": [{"path": p.name, "bytes": p.stat().st_size} for p in sorted(root.iterdir())],
    }
    (root / "manifest.json").write_text(json.dumps(manifest))
    return records


def archive(root: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(target, "w", format=tarfile.USTAR_FORMAT) as tar:
        for path in sorted(root.iterdir()):
            tar.add(path, arcname=path.name)
