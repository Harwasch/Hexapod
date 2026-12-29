"""CPU-only learned matching ablations. The live worker never loads LightGlue."""

import argparse
import hashlib
import io
import json
import resource
import sys
import time
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest.mock import patch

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
from sim.placement import DATA, capture, load, room, video, wide
from sim.room import look

SOURCE = "5a650c444718caffc2669dc0094cde908f42dd73"
RELEASE = "v0.1_arxiv"
ALIKED_REVISION = "683d7c65197395c0b3f01ebe76e1084a27e73a65"
FILES = {
    "aliked.py": (27607, "bf579653b2d1b5b4d0c88cefd87113b4ea8ce1ad094fa07e2db41c9bc47b178e"),
    "utils.py": (6266, "82c7336f56853e26bd0a7cf69e1706f32910d9ac53a059e19820e0a8a7ccaa8a"),
    "aliked-n16.pth": (2738091, "5be8704840ed662d9d8c561bf7279c222092674e7eb05fd0feab94899e9d82f2"),
    "aliked_lightglue.pth": (
        47632827,
        "d975e965b105311a6143194852297dff4f02aea5cc2e10cecfed966ca0e22503",
    ),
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


def verified_module(name: str) -> ModuleType:
    module = ModuleType("offline_glue." + name)
    module.__package__ = "offline_glue"
    code = checked(DATA, name + ".py")
    exec(compile(code, name + ".py", "exec"), vars(module))  # noqa: S102 - pinned bytes only
    return module


def detector() -> Any:
    import torch

    state = torch.load(
        io.BytesIO(checked(DATA, "aliked-n16.pth")), map_location="cpu", weights_only=True
    )
    with patch.dict(sys.modules, {"offline_glue.utils": verified_module("utils")}):
        module = verified_module("aliked")
    with patch.object(torch.hub, "load_state_dict_from_url", return_value=state):
        return module.ALIKED(model_name="aliked-n16", max_num_keypoints=3500).eval()


class Glue:
    def __init__(self, aliked: bool = False) -> None:
        import torch

        torch.set_num_threads(1)
        self.extractor = detector() if aliked else None
        raw = checked(DATA, "aliked_lightglue.pth" if aliked else "sift_lightglue.pth")
        model = verified_module("lightglue").LightGlue(
            features=None, input_dim=128, add_scale_ori=not aliked, flash=False
        )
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

    def extract(self, luma: np.ndarray, mask: np.ndarray | None) -> dict[str, Any] | None:
        if self.extractor is None:
            return roots(luma, mask)
        import torch

        size = luma.shape[::-1]
        with torch.inference_mode():
            raw = self.extractor(
                {"image": torch.tensor(luma, dtype=torch.float32)[None, None] / 255}
            )
        xy = raw["keypoints"][0].numpy()
        keep = ((xy >= 0) & (xy < np.array(size) - 0.5)).all(axis=1)
        ids = np.flatnonzero(keep)
        if mask is not None:
            x, y = np.rint(xy[ids]).astype(int).T
            ids = ids[mask[y, x] > 0]
        if len(ids) < 16:
            return None
        ids = ids[spatial(xy[ids], raw["keypoint_scores"][0].numpy()[ids], size, 768)]
        return {
            "keypoints": raw["keypoints"][:, ids],
            "descriptors": raw["descriptors"][:, ids],
            "image_size": torch.tensor([list(size)], dtype=torch.float32),
        }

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
        source = self.extract(image, mask)
        if not source:
            return None
        with torch.inference_mode():
            pairs = self.net({"image0": source, "image1": query})["matches"][0].numpy()
        xy = source["keypoints"][0].numpy()[pairs[:, 0]].astype(float)
        xyz = tangents(frame, xy)[:, 0] if len(xy) else np.empty((0, 3))
        uv = query["keypoints"][0].numpy()[pairs[:, 1]].astype(float)
        return View(xyz, np.empty((len(xy), 0)), Patches.prepare(frame, image, mask, allowed), uv)


def correct(case: str, world: np.ndarray, uv: np.ndarray, truth: np.ndarray) -> np.ndarray:
    """Fused-frame observations within five pixels using the known query camera."""
    local = (world - truth[:3]) @ axes(truth)
    if case.startswith(("xyz-", "desk2-")):
        pred = local[:, :2] / np.maximum(local[:, 2:], 1e-6) * 525 + [319.5, 179.5]
    elif case.startswith("visits7093-"):
        f = 287 if "-2" in case else 247
        k = np.array([[f, 0, 323.5], [0, f, 176.5], [0, 0, 1.0]])
        pred = cv2.projectPoints(
            local, np.zeros(3), np.zeros(3), k, np.array([-0.135, 0.025, 0.0006, -0.0004, 0])
        )[0][:, 0]
    else:
        raise ValueError("Use development queries with known calibration only")
    return uv[(local[:, 2] > 0) & (np.linalg.norm(pred - uv, axis=1) < 5)]


def extent(parts: list[np.ndarray]) -> tuple[int, float]:
    if not parts:
        return 0, 0.0
    xy = np.concatenate(parts)
    _, keep = np.unique(np.rint(xy), axis=0, return_index=True)
    area = cv2.contourArea(cv2.convexHull(xy[keep].astype(np.float32))) if len(keep) >= 3 else 0
    return len(keep), round(area / 2304, 2)


def variants() -> None:
    # Same development room and scan, additional modes and opposite corner.
    mesh = room(7093, True)
    for i, pose in enumerate(
        [load("visits7093-2")[1], np.array(look((-1.86, 2.76, 2.47), (0.1, 0.95, -1.5)))]
    ):
        for mode in ("day", "main", "ir"):
            if not i and mode == "day":
                continue
            image = wide(mesh, pose, 1, mode == "main")
            capture(
                f"visits7093-2{'b' if i else ''}-{mode}",
                pose,
                video(image, 7095 + i, mode, wind=True),
            )


DEVELOPMENT = [
    "visits7093-" + kind for kind in ("2", "2b-day", "2-main", "2b-main", "2-ir", "2b-ir", "1", "3")
] + [f"{scene}-{i}" for scene in ("xyz", "desk2") for i in (114, 294, 486)]


def evaluate(mode: str, names: list[str]) -> None:
    cv2.setNumThreads(1)
    start = time.perf_counter()
    cpu = time.process_time()
    glue = Glue(mode == "aliked") if mode in ("glue", "aliked") else None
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
            query = glue.extract(image, allowed)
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
                    tapo=True, chance=True, pool=True, lens_prior=False, learned=model
                ),
            )
        wall = time.perf_counter() - start
        used = time.process_time() - cpu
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
                support.append(correct(name, xyz, uv, truth))
        print(
            json.dumps(
                {
                    "mode": mode,
                    "case": name,
                    "state": state,
                    "errors": score,
                    "wall": wall,
                    "peak": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024,
                    "cpu": used,
                    "unique": extent(support),
                    "best": max((extent([row]) for row in support), default=(0, 0.0)),
                    "gates": [s["gate"] for s in tr.steps if s["gate"] not in ("coarse", "photo")][
                        -4:
                    ],
                }
            ),
            flush=True,
        )
        start = time.perf_counter()
        cpu = time.process_time()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["sift", "scale", "native", "glue", "aliked", "variants"])
    parser.add_argument("cases", nargs="*", choices=None)
    args = parser.parse_args()
    if args.mode == "variants":
        cv2.setNumThreads(1)
        variants()
    elif set(args.cases) - set(DEVELOPMENT):
        parser.error("Use only the development list")
    else:
        evaluate(args.mode, args.cases or DEVELOPMENT)
