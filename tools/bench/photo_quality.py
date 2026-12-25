"""Photo layer quality on held-out keyframes: PSNR, SSIM and LPIPS, live size vs Fast.

    <python with numpy, PIL, scikit-image, torch, lpips> tools/bench/photo_quality.py \
        <work dir from photo_build.py> <out.json> [--every 4] [--width 960]

Every `--every`-th keyframe of the Fast build is held out. The Photo layer is rebuilt from
the rest and rendered from each held-out camera, then compared to that keyframe's own
image. The same render is done twice, once with the live-size keyframes (640x360) and once
with the Fast full-resolution ones (1920x1080); geometry (poses, depth grids) is the same
in both, so the difference is the photo pixels alone.

The render follows the viewer (apps/web/src/scene/layers/patch.ts `depthPatch`): each
keyframe is its T2KF depth grid as a triangle mesh (a vertex per grid cell centre,
+Y up, looking down -Z, a face dropped when its depths spread by 8 % or more), textured
with the keyframe image (bilinear, like a WebGL texture). It is rasterised here on the
CPU by sampling every triangle densely in texture space (2 samples per output pixel per
axis) and z-buffering the samples into the held-out camera, averaging the samples that land
on one pixel (a box filter, standing in for mipmapping). Where several keyframes cover a
pixel, the nearest surface wins and, within 3 % of it, the keyframe closest in pose.
Spz depth tiles are not rendered (they are colour at 2-4 cm cells, under the patches).

Scores are over pixels some kept keyframe covers (the same mask for both sizes, reported
as `coverage`). For SSIM and LPIPS the uncovered pixels are filled with the ground truth
in both renders, so they count as perfect in both. LPIPS is the AlexNet variant
(`lpips` 0.1), on the CPU.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import struct
import time
from io import BytesIO
from pathlib import Path

import numpy as np
from PIL import Image

HEADER = struct.Struct("<4sHH4f")


def read_t2kf(path: Path) -> tuple[np.ndarray, tuple[float, float, float, float], np.ndarray]:
    data = path.read_bytes()
    magic, gw, gh, *k = HEADER.unpack_from(data)
    assert magic == b"T2KF", path
    end = HEADER.size + 2 * gw * gh
    grid = np.frombuffer(data, "<u2", gw * gh, HEADER.size).reshape(gh, gw) / 1000.0
    rgb = np.asarray(Image.open(BytesIO(data[end:])).convert("RGB"))
    return grid, tuple(k), rgb  # type: ignore[return-value]


def rotation(q: list[float]) -> np.ndarray:
    x, y, z, w = q
    return np.array(
        [
            [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
        ]
    )


class View:
    def __init__(self, entry: dict, directory: Path) -> None:
        self.index = entry["index"]
        self.centre = np.array(entry["pose"][:3])
        self.rot = rotation(entry["pose"][3:])
        self.grid, self.k, self.rgb = read_t2kf(directory / entry["file"])
        self.forward = -self.rot[:, 2]


def surface(view: View, sw: int, sh: int):
    """World positions of a dense texture-space sampling of the patch mesh, and its UVs."""
    grid = view.grid
    gh, gw = grid.shape
    fx, fy, cx, cy = view.k
    gy, gx = np.mgrid[0:gh, 0:gw]
    u, v = (gx + 0.5) / gw, (gy + 0.5) / gh
    local = np.stack(((u - cx) * grid / fx, (cy - v) * grid / fy, -grid), axis=-1)
    world = local @ view.rot.T + view.centre

    su = (np.arange(sw) + 0.5) / sw
    sv = (np.arange(sh) + 0.5) / sh
    tx = su * gw - 0.5
    ty = sv * gh - 0.5
    inside_x = (tx >= 0) & (tx <= gw - 1)
    inside_y = (ty >= 0) & (ty <= gh - 1)
    tx, ty = tx[inside_x], ty[inside_y]
    x0 = np.minimum(np.floor(tx).astype(int), gw - 2)
    y0 = np.minimum(np.floor(ty).astype(int), gh - 2)
    fxs = (tx - x0)[None, :]
    fys = (ty - y0)[:, None]
    X0, Y0 = (
        np.broadcast_to(x0[None, :], (len(ty), len(tx))),
        np.broadcast_to(y0[:, None], (len(ty), len(tx))),
    )
    FX, FY = np.broadcast_to(fxs, X0.shape), np.broadcast_to(fys, X0.shape)
    upper = FX + FY > 1  # triangle (x+1,y), (x,y+1), (x+1,y+1)
    d00, d10 = grid[Y0, X0], grid[Y0, X0 + 1]
    d01, d11 = grid[Y0 + 1, X0], grid[Y0 + 1, X0 + 1]

    def ok(a, b, c):
        near = np.minimum(np.minimum(a, b), c)
        far = np.maximum(np.maximum(a, b), c)
        return (near >= 0.15) & (far <= 10) & (far - near < 0.08 * near)

    valid = np.where(upper, ok(d10, d01, d11), ok(d00, d01, d10))
    p00, p10 = world[Y0, X0], world[Y0, X0 + 1]
    p01, p11 = world[Y0 + 1, X0], world[Y0 + 1, X0 + 1]
    lower_p = p00 + FX[..., None] * (p10 - p00) + FY[..., None] * (p01 - p00)
    upper_p = p11 + (1 - FX[..., None]) * (p01 - p11) + (1 - FY[..., None]) * (p10 - p11)
    points = np.where(upper[..., None], upper_p, lower_p)
    rows = np.nonzero(inside_y)[0]
    cols = np.nonzero(inside_x)[0]
    return points[valid], rows[np.nonzero(valid)[0]], cols[np.nonzero(valid)[1]]


def project(target: View, points: np.ndarray, tw: int, th: int):
    local = (points - target.centre) @ target.rot
    depth = -local[:, 2]
    fx, fy, cx, cy = target.k
    with np.errstate(divide="ignore", invalid="ignore"):
        px = (cx + fx * local[:, 0] / depth) * tw
        py = (cy - fy * local[:, 1] / depth) * th
    keep = (depth > 0.05) & (px >= 0) & (px < tw) & (py >= 0) & (py < th)
    pixel = py[keep].astype(int) * tw + px[keep].astype(int)
    return keep, pixel, depth[keep]


def splat(pixel: np.ndarray, depth: np.ndarray, colours: list[np.ndarray], n: int):
    zmin = np.full(n, np.inf)
    np.minimum.at(zmin, pixel, depth)
    front = depth <= zmin[pixel] * 1.01 + 0.005
    count = np.bincount(pixel[front], minlength=n)
    out = []
    for colour in colours:
        c = colour[front]
        acc = np.stack([np.bincount(pixel[front], c[:, i], minlength=n) for i in range(3)], -1)
        out.append(acc / np.maximum(count, 1)[:, None])
    return zmin, out


def sample(rgb: np.ndarray, sw: int, sh: int, rows: np.ndarray, cols: np.ndarray) -> np.ndarray:
    """The texture at the sample grid, bilinear (PIL's resize matches texel centres)."""
    if rgb.shape[:2] != (sh, sw):
        rgb = np.asarray(Image.fromarray(rgb).resize((sw, sh), Image.Resampling.BILINEAR))
    return rgb[rows, cols].astype(np.float64)


def render(target: View, sources: dict[str, list[View]], tw: int, th: int):
    n = tw * th
    sw, sh = 2 * tw, 2 * th
    names = list(sources)
    best_z = np.full(n, np.inf)
    layers = []
    for rank, views in enumerate(zip(*sources.values(), strict=True)):
        points, rows, cols = surface(views[0], sw, sh)
        keep, pixel, depth = project(target, points, tw, th)
        colours = [sample(v.rgb, sw, sh, rows[keep], cols[keep]) for v in views]
        zmin, out = splat(pixel, depth, colours, n)
        layers.append((rank, zmin, out))
        best_z = np.minimum(best_z, zmin)
    images = {name: np.zeros((n, 3)) for name in names}
    chosen = np.full(n, False)
    for _rank, zmin, out in layers:  # ranked by pose: the first in-front layer wins
        take = ~chosen & np.isfinite(zmin) & (zmin <= best_z * 1.03)
        for name, colour in zip(names, out, strict=True):
            images[name][take] = colour[take]
        chosen |= take
    return {k: v.reshape(th, tw, 3) for k, v in images.items()}, chosen.reshape(th, tw)


def neighbours(target: View, pool: list[int], views: list[View], count: int) -> list[int]:
    scored = []
    for i in pool:
        v = views[i]
        angle = math.acos(float(np.clip(v.forward @ target.forward, -1, 1)))
        if angle < math.radians(60):
            scored.append((float(np.linalg.norm(v.centre - target.centre)) + 0.5 * angle, i))
    return [i for _, i in sorted(scored)[:count]]


def psnr(a: np.ndarray, b: np.ndarray, mask: np.ndarray) -> float:
    mse = float(np.mean(((a - b) / 255.0)[mask] ** 2))
    return 10 * math.log10(1 / mse) if mse > 0 else float("inf")


def recorded_views(directory: Path, keyframes_py: Path, out: Path) -> list[View]:
    """The live keyframes the Office place stored, as the API serves them.

    Reads `<directory>/snapshot` and `previews/<version>` (tools/bench/office_dir.py) and
    applies the API's own read fix (apps/api `keyframes.sensor_keyframe`: sensor
    orientation, full range), loaded from its file so no app settings are needed.
    """
    import importlib.util

    spec = importlib.util.spec_from_file_location("api_keyframes", keyframes_py)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    snapshot = json.loads((directory / "snapshot").read_text())
    rows = sorted(
        (e for e in snapshot["elements"] if e["layer"] == "photo" and e["class"] == "keyframe"),
        key=lambda e: e["deviceMs"] or 0,
    )
    out.mkdir(parents=True, exist_ok=True)
    views = []
    for n, row in enumerate(rows):
        raw = (directory / "previews" / str(int(row["version"]))).read_bytes()
        fixed = module.sensor_keyframe(raw, row["id"], row["pose"])
        name = f"kf_{n:04d}.t2kf"
        (out / name).write_bytes(fixed)
        views.append(View({"index": n, "pose": row["pose"], "file": name}, out))
    return views


class Scorer:
    def __init__(self) -> None:
        # lpips 0.1 ships its linear-layer weights in the pre-1.6 pickle format, which
        # torch 2.6+ refuses under weights_only. They come from the installed package.
        os.environ.setdefault("TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD", "1")
        import lpips  # type: ignore[import-not-found]
        import torch
        from skimage.metrics import structural_similarity

        torch.set_num_threads(4)
        self.torch = torch
        self.net = lpips.LPIPS(net="alex", verbose=False)
        self.ssim = structural_similarity

    def lpips(self, a: np.ndarray, b: np.ndarray) -> float:
        torch = self.torch
        t = [torch.from_numpy(x).permute(2, 0, 1)[None].float() / 127.5 - 1 for x in (a, b)]
        with torch.no_grad():
            return float(self.net(t[0], t[1]).item())

    def score(self, image: np.ndarray, truth: np.ndarray, mask: np.ndarray) -> dict:
        filled = np.where(mask[..., None], image, truth)
        u8 = np.clip(np.rint(filled), 0, 255).astype(np.uint8)
        t8 = truth.astype(np.uint8)
        _, smap = self.ssim(t8, u8, channel_axis=2, data_range=255, full=True)
        return {
            "psnr": round(psnr(image, truth, mask), 3),
            "ssim": round(float(smap.mean(axis=2)[mask].mean()), 4),
            "lpips": round(self.lpips(t8, u8), 4),
            "_pair": np.concatenate((t8, u8), axis=1),
        }


def evaluate(
    sets: dict[str, list[View]],
    reference: list[View],
    scorer: Scorer,
    *,
    every: int,
    width: int,
    count: int,
    save: Path | None,
) -> dict:
    """Hold out every `every`-th view of `reference`; render each set from the rest."""
    held = [i for i in range(len(reference)) if i % every == every // 2]
    pool = [i for i in range(len(reference)) if i not in held]
    h, w = reference[0].rgb.shape[:2]
    tw, th = width, round(width * h / w)
    frames = []
    for i in held:
        target = reference[i]
        near = neighbours(target, pool, reference, count)
        if not near:
            continue
        images, mask = render(target, {n: [v[j] for j in near] for n, v in sets.items()}, tw, th)
        truth = np.asarray(
            Image.fromarray(target.rgb).resize((tw, th), Image.Resampling.BOX)
        ).astype(np.float64)
        row: dict = {
            "keyframe": target.index,
            "sources": len(near),
            "coverage": round(float(mask.mean()), 4),
        }
        if mask.mean() < 0.05:
            row["skipped"] = "under 5 % covered"
            frames.append(row)
            continue
        for name, image in images.items():
            scores = scorer.score(image, truth, mask)
            pair = scores.pop("_pair")
            row[name] = scores
            if save:
                save.mkdir(parents=True, exist_ok=True)
                Image.fromarray(pair).save(save / f"kf{target.index:06d}-{name}.jpg", quality=90)
        frames.append(row)
        print(json.dumps(row), flush=True)
    scored = [f for f in frames if "skipped" not in f]

    def mean(name: str, key: str) -> float | None:
        values = [f[name][key] for f in scored]
        return round(float(np.mean(values)), 4) if values else None

    return {
        "evalSize": [tw, th],
        "keyframes": len(reference),
        "heldOut": len(held),
        "scored": len(scored),
        "coverage": round(float(np.mean([f["coverage"] for f in scored])), 4) if scored else None,
        **{name: {k: mean(name, k) for k in ("psnr", "ssim", "lpips")} for name in sets},
        "frames": frames,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("work", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--every", type=int, default=4)
    parser.add_argument("--width", type=int, default=960)
    parser.add_argument("--neighbours", type=int, default=8)
    parser.add_argument(
        "--recorded", type=Path, help="office_dir.py folder: score its live keyframes"
    )
    parser.add_argument("--save", type=Path, help="write side-by-side JPEGs here")
    args = parser.parse_args()
    began = time.monotonic()
    scorer = Scorer()

    docs = {
        name: json.loads((args.work / name / "photo.json").read_text()) for name in ("live", "fast")
    }
    entries = {name: doc["keyframes"] for name, doc in docs.items()}
    if [e["index"] for e in entries["live"]] != [e["index"] for e in entries["fast"]]:
        raise SystemExit("live and fast builds kept different keyframes")
    views = {name: [View(e, args.work / name) for e in entries[name]] for name in entries}
    options = {"every": args.every, "count": args.neighbours}
    result = evaluate(views, views["fast"], scorer, width=args.width, save=args.save, **options)
    tw, th = result["evalSize"]
    result["method"] = (
        "tools/bench/photo_build.py + photo_quality.py: Office capture (local .hexcap copy,"
        " 2026-12-23), Photo layer built by fullres_photo.build at live (640x360, q88) and"
        f" Fast (1920x1080, q90) size; every {args.every}th keyframe held out; patches of the"
        f" {args.neighbours} nearest kept keyframes rendered from the held-out camera at"
        f" {tw}x{th} (CPU, viewer's depthPatch mesh); scores over covered pixels"
    )
    result["lpipsNet"] = "alex (lpips 0.1, CPU)"
    if args.recorded:
        api = Path(__file__).resolve().parents[2] / "apps/api/app/services/keyframes.py"
        live = recorded_views(args.recorded, api, args.work / "recorded")
        recorded = evaluate(
            {"recorded": live},
            live,
            scorer,
            width=live[0].rgb.shape[1],
            save=args.save and args.save / "recorded",
            **options,
        )
        recorded["method"] = (
            "the keyframes the live worker stored for Office (local dump, API read fix applied),"
            f" every {args.every}th held out, rendered from the {args.neighbours} nearest others"
            " at their own 640x360; ground truth is the stored live frame itself"
        )
        result["recorded"] = recorded
    result["seconds"] = round(time.monotonic() - began, 1)
    args.out.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({k: result[k] for k in ("live", "fast", "coverage", "scored")}))


if __name__ == "__main__":
    main()
