"""Run the appearance decomposition on overlapping native atlas tiles on Modal."""

import sys
from pathlib import Path

import numpy as np
from PIL import Image


def starts(length, size=768, overlap=128):
    return [*range(0, max(0, length - size), size - overlap), max(0, length - size)]


def decompose(image, predict):
    width, height = image.size
    accum = np.zeros((height, width, 5), np.float32)
    for y in starts(height):
        for x in starts(width):
            tile = image.crop((x, y, min(width, x + 768), min(height, y + 768)))
            albedo, material = predict(tile)
            h, w = albedo.shape[:2]

            # Taper overlap in both axes. A nonzero edge weight preserves atlas borders.
            def taper(n):
                return np.minimum(
                    1.0, np.minimum(np.arange(n) + 1, n - np.arange(n)) / 128
                )

            weight = (taper(h)[:, None] * taper(w)[None, :]).astype(np.float32)
            window = accum[y : y + h, x : x + w]
            window[:, :, :3] += albedo * weight[:, :, None]
            window[:, :, 3] += material[:, :, 0] * weight
            window[:, :, 4] += weight
    accum[:, :, :4] /= accum[:, :, 4:]
    return (
        Image.fromarray(
            (np.clip(accum[:, :, :3], 0, 1) * 255).round().astype(np.uint8)
        ),
        Image.fromarray((np.clip(accum[:, :, 3], 0, 1) * 255).round().astype(np.uint8)),
    )


def main(obj):
    import torch
    from diffusers import MarigoldIntrinsicsPipeline

    pipeline = MarigoldIntrinsicsPipeline.from_pretrained(
        "prs-eth/marigold-iid-appearance-v1-1",
        revision="e7280a0a0fc5a0df0b36050882b3d8b77da22fd9",
        torch_dtype=torch.float16,
    ).to("cuda")
    pipeline.set_progress_bar_config(disable=True)

    def predict(tile):
        return pipeline(
            tile,
            num_inference_steps=4,
            processing_resolution=0,
            generator=torch.Generator(device="cuda").manual_seed(42),
        ).prediction

    maps = [
        line.split(maxsplit=1)[1]
        for line in obj.with_suffix(".mtl").read_text().splitlines()
        if line.strip().startswith("map_Kd ")
    ]
    if not maps:
        raise ValueError("no diffuse texture in OpenMVS material library")
    for name in set(maps):
        source = obj.parent / name
        with Image.open(source) as image:
            albedo, roughness = decompose(image.convert("RGB"), predict)
        albedo.save(source.with_suffix(".albedo.png"))
        roughness.save(source.with_suffix(".roughness.png"))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
