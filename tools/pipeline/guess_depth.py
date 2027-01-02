"""Run in the model's own Python, so fusion never has to share memory with torch."""

from __future__ import annotations

import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
from PIL import Image

# Measured on three scans. Overlap gives photos at either end a more central turn.
WIDTH, WINDOW, STEP = 1008, 24, 12
# The photo depth shares this card and may not run out of memory: this program stops first,
# which costs the fill, where the other way round it would cost the model.
MEMORY_SHARE = 0.75


def predict(model: Any, directory: Path, threads: int) -> None:
    """Keep only one window of RGB in memory and the most central depth per photo."""
    with np.load(directory / "cameras.npz") as cameras:
        names = cameras["names"].tolist()
        extrinsics = cameras["extrinsics"].astype(np.float32)
        intrinsics = cameras["intrinsics"].astype(np.float32)

    def read(index: int) -> npt.NDArray[np.uint8]:
        with Image.open(directory.parent / "images" / names[index]) as image:
            scale = WIDTH / image.width
            intrinsics[index, :2] *= scale
            size = (WIDTH, round(image.height * scale))
            return np.asarray(image.convert("RGB").resize(size, Image.Resampling.LANCZOS))

    count = len(names)
    best = np.full(count, np.inf)
    output = None
    photos: dict[int, npt.NDArray[np.uint8]] = {}
    with ThreadPoolExecutor(threads) as pool:
        for start in range(0, max(1, count - WINDOW + STEP), STEP):
            end = min(count, start + WINDOW)
            start = max(0, end - WINDOW)
            window = range(start, end)
            photos = {i: photos[i] for i in window if i in photos}
            missing = [i for i in window if i not in photos]
            photos.update(zip(missing, pool.map(read, missing), strict=True))
            result = model.inference(
                [photos[i] for i in window],
                extrinsics=extrinsics[start:end].copy(),
                intrinsics=intrinsics[start:end].copy(),
                align_to_input_ext_scale=True,
            )
            depth = np.asarray(result.depth, np.float32)
            if depth.ndim != 3 or len(depth) != len(window) or not np.isfinite(depth).all():
                raise ValueError("invalid window depth")
            if output is None:
                output = np.lib.format.open_memmap(
                    directory / "depth.npy", "w+", np.float32, (count, *depth.shape[1:])
                )
            for i in window:
                offset = abs(i - (start + end - 1) / 2)
                if offset < best[i]:
                    output[i] = depth[i - start]
                    best[i] = offset


def main() -> None:
    import torch
    from depth_anything_3.api import DepthAnything3  # type: ignore[import-not-found]

    torch.cuda.set_per_process_memory_fraction(MEMORY_SHARE)
    model = DepthAnything3.from_pretrained(os.environ["GUESS_WEIGHTS"]).to("cuda").eval()
    with torch.inference_mode():
        predict(model, Path.cwd(), int(sys.argv[1]))
    sys.stdout.write(f"peak GPU memory {torch.cuda.max_memory_reserved() / 2**30:.1f} GB\n")


if __name__ == "__main__":
    main()
