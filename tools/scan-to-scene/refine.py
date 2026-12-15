"""Deterministic Blender candidate loop, with a separate directory per attempt."""

import argparse
import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image


def score(pairs, distance):
    views = []
    for real, rendered in pairs:
        with Image.open(real) as a, Image.open(rendered) as b:
            if a.size != b.size:
                raise ValueError("render and sensor dimensions differ")
            x, y = (
                np.asarray(img.convert("RGB"), dtype=np.float32) / 255 for img in (a, b)
            )
        mse = float(np.mean((x - y) ** 2, dtype=np.float64))
        views.append(
            {
                "file": real.name,
                "psnr": float(-10 * np.log10(max(mse, 1e-12))),
                "lpips": float(distance(x, y)),
            }
        )
    if not views or not all(np.isfinite(v["lpips"]) for v in views):
        raise ValueError("no finite evaluation")
    return {
        "views": views,
        **{k: float(np.mean([v[k] for v in views])) for k in ("psnr", "lpips")},
    }


def perceptual():
    import lpips
    import torch

    device = "cuda" if torch.cuda.is_available() else "cpu"
    net = lpips.LPIPS(net="alex").eval().to(device)

    @torch.inference_mode()
    def distance(a, b):
        def image(x):
            return torch.from_numpy(x).permute(2, 0, 1).unsqueeze(0).to(device) * 2 - 1

        return net(image(a), image(b)).item()

    return distance


def loop(output, iterations, evaluate):
    output.mkdir(parents=True, exist_ok=False)
    best = None
    with (output / "iterations.jsonl").open("x") as log:
        for i in range(iterations + 1):
            run = output / f"step-{i:02d}"
            run.mkdir()
            result = evaluate(i, run)
            improved = best is None or (
                result["psnr"] >= best["psnr"]
                and result["lpips"] <= best["lpips"]
                and (result["psnr"] > best["psnr"] or result["lpips"] < best["lpips"])
            )
            log.write(
                json.dumps(
                    {"iteration": i, "accepted": improved, **result}, allow_nan=False
                )
                + "\n"
            )
            log.flush()
            if not improved:
                break
            best = result
            if iterations:
                (output / "best.txt").write_text(run.name + "\n")
    return best


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("glb", type=Path)
    parser.add_argument("holdout", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--iterations", type=int, choices=range(11), default=4)
    parser.add_argument("--blender", default="blender")
    args = parser.parse_args()
    cameras = (args.holdout / "cameras.json").resolve()
    rows = json.loads(cameras.read_text())
    if not rows or any(Path(r["file"]).name != r["file"] for r in rows):
        raise ValueError("invalid holdout manifest")
    distance = perceptual()

    def evaluate(i, run):
        subprocess.run(
            [
                args.blender,
                "-b",
                "-t",
                "4",
                "--factory-startup",
                "--disable-autoexec",
                "--python-exit-code",
                "1",
                "-P",
                str(Path(__file__).with_name("render.py")),
                "--",
                str(args.glb.resolve()),
                str(cameras),
                str(run.resolve()),
                str(i),
            ],
            check=True,
        )
        pairs = [
            (args.holdout / r["file"], run / f"{j:05d}.png") for j, r in enumerate(rows)
        ]
        result = score(pairs, distance)
        if args.iterations == 0:
            # Server publishes the baked source and scores. Do not duplicate the
            # scene, held-out photos or full-resolution render set in this artifact.
            shutil.rmtree(run)
        return result

    loop(args.output, args.iterations, evaluate)


if __name__ == "__main__":
    main()
