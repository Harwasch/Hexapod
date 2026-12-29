"""CPU-only learned matching ablations. The live worker never loads LightGlue."""

import argparse
import hashlib
import io
import json
import resource
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from buildup.geometry import Frame
from register.automatic import Strategy, View, allowed_pixels, camera_mask, locate, reference, sift
from register.diagnostics import Trace
from register.mesh import axes
from register.retrieval import describe, shortlist
from register.solve import errors, gray, interior
from register.surface import Patches, reliable, tangents
from register.xfeat import WideXFeat, XFeat, mutual
from sim.placement import DATA, load
from sim.real_pairs import agreement

SOURCE = "5a650c444718caffc2669dc0094cde908f42dd73"
RELEASE = "v0.1_arxiv"
FILES = {
    "lightglue.py": (26417, "dcb75b9cad1985c5e7a537c512d4318d47fbcc99df75b39a513de60e027c039f"),
    "sift_lightglue.pth": (
        47632573,
        "5b52b8d9982d43532dc042606b346bb9594c9f5a4bd6f64362c63866287b4ac0",
    ),
}


def checked(folder: Path, name: str) -> bytes:
    length, expected = FILES[name]
    path = folder / name
    if path.stat().st_size != length:
        raise ValueError("Unexpected LightGlue file")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("Unexpected LightGlue digest")
    return data


def spatial(xy: np.ndarray, scores: np.ndarray, size: tuple[int, int], limit: int) -> np.ndarray:
    """Round-robin across image cells, strongest corners first in each."""
    cells = np.floor(xy / size * [8, 6]).astype(int)
    count = np.zeros((8, 6), int)
    rounds = np.zeros(len(scores), int)
    for i in np.argsort(-scores):
        x, y = cells[i]
        rounds[i] = count[x, y]
        count[x, y] += 1
    return np.lexsort((-scores, rounds))[:limit]


def roots(luma: np.ndarray, mask: np.ndarray | None) -> dict[str, Any] | None:
    import torch

    keys, desc = cv2.SIFT.create(nfeatures=3500, contrastThreshold=0.018).detectAndCompute(
        luma, mask
    )
    if len(keys) < 16:
        return None
    xy = np.array([p.pt for p in keys])
    size = luma.shape[::-1]
    ids = spatial(xy, np.array([p.response for p in keys]), size, 768)
    bins = desc[ids]
    root = np.sqrt(bins / np.maximum(1, bins.sum(axis=1, keepdims=True)))
    arrays = {
        "keypoints": xy[ids],
        "descriptors": root,
        "image_size": np.array(size),
        "scales": np.array([keys[i].size for i in ids]),
        "oris": np.deg2rad([keys[i].angle for i in ids]),
    }
    return {k: torch.tensor(v, dtype=torch.float32)[None] for k, v in arrays.items()}


class Glue:
    def __init__(self) -> None:
        import torch

        torch.set_num_threads(1)
        code = checked(DATA, "lightglue.py")
        raw = checked(DATA, "sift_lightglue.pth")
        module: dict[str, Any] = {"__name__": "offline_lightglue"}
        exec(compile(code, "lightglue.py", "exec"), module)  # noqa: S102 - pinned source bytes above
        # Avoid the upstream automatic download and permissive partial load.
        model = module["LightGlue"](features=None, input_dim=128, add_scale_ori=True, flash=False)
        state = torch.load(io.BytesIO(raw), map_location="cpu", weights_only=True)
        for i in range(9):
            for layer in ("self_attn", "cross_attn"):
                state = {
                    key.replace(f"{layer}.{i}", f"transformers.{i}.{layer}"): v
                    for key, v in state.items()
                }
        # This derived buffer is created by newer upstream inference code.
        state["confidence_thresholds"] = model.confidence_thresholds
        model.load_state_dict(state, strict=True)
        self.net = model.eval()

    def pair(self, frame: Frame, query: dict[str, Any]) -> View | None:
        import torch

        image = gray(frame.rgb)
        mask = interior(
            cv2.resize(
                frame.depth.astype(np.float32) * 0.001,
                image.shape[::-1],
                interpolation=cv2.INTER_NEAREST_EXACT,
            )
        )
        mask &= cv2.resize(
            reliable(frame.depth), image.shape[::-1], interpolation=cv2.INTER_NEAREST_EXACT
        )
        allowed = allowed_pixels(image)
        if allowed is not None:
            mask &= allowed
        source = roots(image, mask)
        if not source:
            return None
        with torch.inference_mode():
            pairs = self.net({"image0": source, "image1": query})["matches"][0].numpy()
        xy = source["keypoints"][0].numpy()[pairs[:, 0]].astype(float)
        xyz = tangents(frame, xy)[:, 0] if len(xy) else np.empty((0, 3))
        uv = query["keypoints"][0].numpy()[pairs[:, 1]].astype(float)
        return View(xyz, np.empty((len(xy), 0)), Patches.prepare(frame, image, mask, allowed), uv)


def correct(
    case: str, world: np.ndarray, uv: np.ndarray, truth: np.ndarray
) -> tuple[int, int, float]:
    if "!" in case:
        return 0, 0, 0.0
    if case.startswith(("xyz", "desk", "room", "plant")):
        return agreement(world, uv, truth)
    f = 287 if "-2" in case else 247
    local = (world - truth[:3]) @ axes(truth)
    k = np.array([[f, 0, 323.5], [0, f, 176.5], [0, 0, 1.0]])
    pred = cv2.projectPoints(
        local, np.zeros(3), np.zeros(3), k, np.array([-0.135, 0.025, 0.0006, -0.0004, 0])
    )[0][:, 0]
    delta = np.linalg.norm(pred - uv, axis=1)
    delta[local[:, 2] <= 0] = np.inf
    keep = delta < 5
    area = cv2.contourArea(cv2.convexHull(uv[keep].astype(np.float32))) if keep.sum() >= 3 else 0
    return int((delta < 2).sum()), int(keep.sum()), round(area / 2304, 2)


def evaluate(mode: str, names: list[str]) -> None:
    cv2.setNumThreads(1)
    start = time.perf_counter()
    glue = Glue() if mode == "glue" else None
    model = (
        (XFeat(DATA) if mode == "native" else WideXFeat(DATA))
        if mode in ("native", "scale")
        else None
    )
    for name in names:
        frames, truth, samples = load(name)
        image = samples[0]
        selected = shortlist({i: describe(f.rgb) for i, f in enumerate(frames)}, image)
        allowed = camera_mask(image, True)
        refs = []
        if glue:
            query = roots(image, allowed)
            if query:
                refs = [v for i in selected if (v := glue.pair(frames[i], query))]
        else:
            refs = [
                v for i in selected if (v := reference(frames[i], learned=model, robust_depth=True))
            ]
        with Trace(30) as tr:
            result = locate(
                refs,
                image,
                temporal=() if glue else tuple(samples[1:]),
                check_patches=True,
                strategy=Strategy(
                    tapo=True, chance=True, pool=True, lens_prior=True, learned=model
                ),
            )
        wall = time.perf_counter() - start
        score = (
            errors(np.array(result["pose"]), truth)
            if result["registration"] == "registered"
            else None
        )
        state = (
            "lost"
            if score is None
            else "correct"
            if "!" not in name and score[0] <= 2 and score[1] <= 0.5
            else "wrong"
        )
        # Compare only fused-frame assignments, so endpoints cannot inflate counts.
        xy, des = (model or sift)(image, allowed)
        support = []
        for view in refs:
            xyz = view.xyz
            if view.paired is not None:
                uv = view.paired
            else:
                if model:
                    pairs = mutual(view.descriptors, des)
                else:
                    raw = cv2.BFMatcher().knnMatch(view.descriptors, des, k=2)
                    pairs = {
                        m.trainIdx: m.queryIdx for m, n in raw if m.distance < 0.75 * n.distance
                    }
                xyz = xyz[list(pairs.values())]
                uv = xy[list(pairs)]
            if len(xyz):
                support.append((len(uv), *correct(name, xyz, uv, truth)))
        print(
            json.dumps(
                {
                    "mode": mode,
                    "case": name,
                    "state": state,
                    "errors": score,
                    "wall": wall,
                    "peak": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024,
                    "best": max(support, key=lambda s: s[2], default=None),
                    "gates": [s["gate"] for s in tr.steps if s["gate"] not in ("coarse", "photo")][
                        -4:
                    ],
                }
            ),
            flush=True,
        )
        start = time.perf_counter()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["sift", "scale", "native", "glue"])
    parser.add_argument("cases", nargs="+")
    args = parser.parse_args()
    evaluate(args.mode, args.cases)
