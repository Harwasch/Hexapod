"""Offline lens ablation, using the same sparse, patch and final gates.

Single-process diagnostic only. Never import into a service. The temporary
projection hooks must cover both sparse adjustment and the patch normal matrix.
"""

import argparse
import json
import sys
from contextlib import ExitStack
from dataclasses import dataclass
from typing import Any
from unittest.mock import patch

import cv2
import numpy as np

from register import adjust
from register import automatic as auto
from register.diagnostics import Trace, record
from register.retrieval import describe, shortlist
from register.solve import errors
from register.surface import Patches
from register.xfeat import WideXFeat
from sim.learned_pairs import DEVELOPMENT
from sim.placement import DATA, cases, load
from sim.placement import DEVELOPMENT as ROOMS
from sim.tum_audit import CROP, REAL, D, prepare


class OutsideBand(Exception):
    pass


@dataclass
class Optics:
    matrix: np.ndarray
    distortion: np.ndarray
    mode: str

    def inside(self, zoom: float) -> bool:
        return bool(np.log(0.97) < zoom < np.log(1.03))

    def linearize(
        self, xyz: np.ndarray, p: np.ndarray, k: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray]:
        if len(p) > 11 and not self.inside(p[6]):
            raise OutsideBand
        matrix = adjust.camera_matrix(k, p)
        uv, j = cv2.projectPoints(xyz, p[:3], p[3:6], matrix, self.distortion)
        jac = np.zeros((len(j), 11))
        jac[:, :6] = j[:, :6]
        if self.mode == "band":
            jac[:, 6] = j[:, 6:8] @ np.diag(matrix)[:2]
        return uv[:, 0], jac

    def project(self, xyz: np.ndarray, p: np.ndarray, k: np.ndarray) -> np.ndarray:
        return cv2.projectPoints(xyz, p[:3], p[3:6], adjust.camera_matrix(k, p), self.distortion)[
            0
        ][:, 0]

    def install(self, stack: ExitStack) -> None:
        if self.mode == "free":
            return
        pnp = cv2.solvePnPRansac
        fit = auto.least_squares
        lens = auto.lens
        radial = auto.monotone
        grid = np.geomspace(180, 480, 14) if self.mode == "range" else [self.matrix[0, 0]]

        def seed(fx: float, fy: float, size: tuple[int, int]) -> np.ndarray:
            if self.mode != "range":
                return self.matrix.copy()
            f = grid[0] if fx != fy else fx
            return lens(f, f, size)

        def solve(x: np.ndarray, y: np.ndarray, k: np.ndarray, _: None, **kwargs: Any) -> tuple:
            return pnp(x, y, k, self.distortion, **kwargs)

        def least(*args: Any, **kwargs: Any) -> Any:
            low, high = kwargs["bounds"]
            low[6], high[6] = np.log(0.97), np.log(1.03)
            return fit(*args, **kwargs)

        def bundle(*args: Any, **kwargs: Any) -> np.ndarray | None:
            try:
                result = adjust.bundle(*args, **kwargs)
                if result is None or self.inside(result[6]):
                    return result
            except OutsideBand:
                pass
            record("bundleLens", clipped=1)
            return None

        def monotone(k: np.ndarray, p: np.ndarray, size: tuple[int, int]) -> bool:
            # Test the known radial polynomial including k3 over the full field.
            m = adjust.camera_matrix(k, p)
            edge = np.maximum(m[:2, 2], np.subtract(size, m[:2, 2])) / np.diag(m)[:2]
            a, b, _, _, c = self.distortion
            end = float(edge @ edge)
            roots = np.roots([21 * c, 10 * b, 3 * a])
            x = np.array([0, end, *[r.real for r in roots if np.isreal(r) and 0 < r.real < end]])
            return radial(k, p, size) and bool(
                np.all(1 + 3 * a * x + 5 * b * x**2 + 7 * c * x**3 > 0)
            )

        # Only the solver's seed list changes. Avoid repeated identical PnP trials.
        class Seeds:
            def __getattr__(self, name: str) -> Any:
                return getattr(np, name)

            def geomspace(self, *args: Any) -> Any:
                return grid[1:]

        stack.enter_context(patch.object(auto, "np", Seeds()))
        for module, name, func in [
            (cv2, "solvePnPRansac", solve),
            (auto, "lens", seed),
            (auto, "least_squares", least),
            (auto, "project", self.project),
            (auto, "linearize", self.linearize),
            (adjust, "linearize", self.linearize),
            (auto, "monotone", monotone),
            (auto, "bundle", bundle),
        ]:
            stack.enter_context(patch.object(module, name, func))


def measure(
    views: list[auto.View],
    truth: np.ndarray,
    samples: np.ndarray,
    optics: Optics,
    model: WideXFeat | None = None,
) -> dict:
    trials: list[dict] = []
    last: dict = {}
    refine = auto.refine

    def trial(
        xyz: np.ndarray, xy: np.ndarray, k: np.ndarray, initial: np.ndarray, sigma: float
    ) -> np.ndarray | None:
        trials.append({"seed": float(k[0, 0]), "view": trace.steps[-1]["values"]["view"], "k": k})
        # Keep a separate measurement of the starting pose even when
        # refinement rejects it. The scorer never chooses by ground truth.
        start = np.linalg.norm(auto.project(xyz, initial, k) - xy, axis=1)
        trials[-1].update(initial=initial, start_score=float(np.maximum(0, 6 - start).sum()))
        p = refine(xyz, xy, k, initial, sigma)
        if p is not None:
            trials[-1]["p"] = p
        elif "p" not in trials[-1]:
            return None
        r = np.linalg.norm(auto.project(xyz, trials[-1]["p"], k) - xy, axis=1)
        trials[-1].update(score=float(np.maximum(0, 1 - (r / 2) ** 2).sum()), refined=p is not None)
        if trials[-1]["view"] == -1:
            local = sys._getframe(1).f_locals
            world, uv = local["xyz"], local["xy"]
            dist = np.linalg.norm(auto.project(world, trials[-1]["p"], k) - uv, axis=1)
            mask = dist < 2
            if mask.sum() >= 3:
                trials[-1]["pool"] = [
                    int(mask.sum()),
                    cv2.contourArea(cv2.convexHull(uv[mask].astype(np.float32))) / 2304,
                    float(np.linalg.eigvalsh(np.cov(world[mask].T))[0]),
                    float(np.sqrt(np.mean(dist[mask] ** 2))),
                ]
        return p

    def observe(gate: str, **values: float) -> None:
        local = sys._getframe(1).f_locals
        if gate in ("refineCount", "refineLens"):
            trials[-1]["p"] = local["params"].copy()
            if gate == "refineLens":
                trials[-1]["active"] = np.flatnonzero(local["solve"].active_mask).tolist()
        if gate == "patchCount":
            last.update(p=local["p"].copy(), k=local["k"])
        if gate == "bundleSpread" or (gate == "bundleLens" and "params" in local):
            last["p"] = local["params"][:11].copy()
        record(gate, **values)

    with ExitStack() as stack, Trace(30) as trace:
        optics.install(stack)
        stack.enter_context(patch.object(auto, "refine", trial))
        stack.enter_context(patch.object(auto, "record", observe))
        stack.enter_context(patch.object(adjust, "record", observe))
        result = auto.locate(
            views,
            samples[0],
            temporal=tuple(samples[1:]),
            check_patches=True,
            strategy=auto.Strategy(tapo=True, chance=True, pool=True, learned=model),
        )
    steps = trace.steps
    coarse = [s["values"] for s in steps if s["gate"] == "coarse"]
    groups = sorted({int(v["view"]) for v in coarse}, key=lambda v: v if v >= 0 else len(views))
    accepted = result["registration"] == "registered"
    best = max(trials, key=lambda t: (t["refined"], t["score"]), default={})
    # The bounded recorder can evict coarse entries. Use retained seed
    # markers instead of assuming fixed step offsets.
    markers = [i for i, s in enumerate(steps) if s["gate"] == "refined" and "fx" in s["values"]]
    end = next((i for i, s in enumerate(steps) if s["gate"] == "patchCount"), len(steps))
    for t, start, stop in zip(trials, markers, markers[1:] + [end] if markers else [], strict=True):
        t["log"] = [s for s in steps[start + 1 : stop] if s["gate"] != "coarse"]
    first = max(trials, key=lambda t: t["start_score"], default={})
    chosen = last or best
    gate = (
        "accept" if accepted else steps[-1]["gate"] if last or not best else best["log"][-1]["gate"]
    )
    pose = np.asarray(result["pose"]) if accepted else auto.pose_of(chosen["p"]) if chosen else None
    return {
        "accepted": accepted,
        "gate": gate,
        "error": errors(pose, truth) if pose is not None else None,
        "fx": float(adjust.camera_matrix(chosen["k"], chosen["p"])[0, 0]) if chosen else None,
        "patch": bool(last),
        "initial": errors(auto.pose_of(first["initial"]), truth) if first else None,
        "pool": [t.get("pool") for t in trials if t["view"] == -1],
        "refined": bool(last or best.get("refined")),
        "coarse": [max(int(v["inliers"]) for v in coarse if v["view"] == i) for i in groups],
        "clips": sum(s["gate"] == "refineLens" and s["values"]["clipped"] for s in steps),
        "trials": [
            [round(t["seed"], 2), t["log"][-1]["gate"], t.get("active", [])] for t in trials
        ],
        "steps": [s for s in steps if s["gate"] != "coarse"],
    }


def wall_trial(mode: str) -> dict:
    # Three partially overlapping observations of textured decor on one wall.
    # The third scan has an independent lateral registration offset.
    rng = np.random.default_rng(54)
    pool = np.array(np.meshgrid(np.arange(-82, 82, 4.0), np.arange(-59, 59, 4))).reshape(2, -1).T
    uv = pool[rng.choice(len(pool), 120, replace=False)] + [384.5, 179.5]
    f = 287
    k = auto.lens(f, f, (640, 360))
    d = np.array([-0.135, 0.025, 0.0, 0.0, 0.0])
    rays = cv2.undistortPoints(uv, k, d)[:, 0]
    xyz = np.c_[rays, np.ones(len(rays))] * 4
    views = []
    for i, (n, m) in enumerate([(51, 39), (50, 44), (51, 41)]):
        ids = np.r_[
            np.arange([22, 22, 10][i]),
            np.arange([22, 39, 61][i], [39, 61, 92][i]),
            np.arange([92, 104, 110][i], [104, 110, 120][i]),
        ]
        cloud = xyz[ids].copy()
        cloud[:, 2] += rng.normal(0, 0.085, n)
        cloud[:, :2] += rng.normal(0, 0.75 * 4 / f, (n, 2))
        cloud[:, 0] += [0, 0, 12][i] * 4 / f
        cloud[m:] = rng.uniform([-2, -1, 2], [2, 1, 6], (n - m, 3))
        cloud *= 0.70
        views.append(auto.View(cloud, np.empty((n, 0)), paired=uv[ids]))
    # Independent patch evidence. Render a planar texture into the query and
    # three displaced pinhole photos, then corrupt their scan depths.
    image = cv2.GaussianBlur(rng.integers(0, 256, (360, 640), dtype=np.uint8), (5, 5), 0.9)
    y, x = np.mgrid[:360, :640]
    for i, view in enumerate(views):
        centre = np.array([-0.38 + i * 0.38, 0.22, 0.28])

        def world(xy: np.ndarray, origin: np.ndarray = centre) -> np.ndarray:
            return np.c_[(xy - [319.5, 179.5]) / 350, np.ones(len(xy))] * (2.8 - origin[2]) + origin

        grid = world(np.c_[x.ravel(), y.ravel()])
        src = (
            cv2.projectPoints(grid, np.zeros(3), np.zeros(3), k, d)[0]
            .reshape(360, 640, 2)
            .astype(np.float32)
        )
        photo = cv2.remap(image, src, None, cv2.INTER_LINEAR)
        mask = (np.abs(src - [384.5, 179.5]) < [82, 59]).all(2).astype(np.uint8)
        xy = cv2.goodFeaturesToTrack(photo, 400, 0.005, 10, mask=mask)[:, 0].astype(float)
        points = np.stack([world(xy + t) for t in [[0, 0], [1, 0], [0, 1]]], axis=1)
        points[:, :, 2] += rng.normal(0, 0.0595, (len(xy), 1))
        if i == 2:
            points[:, :, 0] += 12 * 2.8 / f
            centre[0] += 12 * 2.8 / f
        view.patches = Patches(photo, xy, points, centre, None)
    truth = auto.pose_of(np.zeros(11))
    return measure(
        views, truth, image[None], Optics(k, np.zeros(5) if mode == "range" else d, mode)
    )


def original(name: str) -> tuple[list[auto.View], np.ndarray, np.ndarray]:
    frames, truth, samples = load(name)
    selection = shortlist({i: describe(f.rgb) for i, f in enumerate(frames)}, samples[0])
    views = [v for i in selection if (v := auto.reference(frames[i], robust_depth=True))]
    return views, truth, samples


def run(group: str) -> None:
    cv2.setNumThreads(1)

    def emit(name: str, mode: str, result: dict) -> None:
        if "!" in name:
            for key in ("error", "initial"):
                result[key] = None
        print(json.dumps({"name": name, "mode": mode, **result}), flush=True)

    if group == "wall":
        for mode in ("free", "range", "fixed", "band"):
            emit("wall", mode, wall_trial(mode))
        return
    if group in ("public", "dense"):
        model = WideXFeat(DATA) if group == "dense" else None
        for name in REAL[:6] if model else REAL:
            data = prepare(name, model)
            for mode in ("fixed", "band", "free"):
                emit(name, mode, measure(*data, Optics(CROP, D, mode), model))
        return
    if group == "baseline":
        for name in REAL:
            emit(name, "original", measure(*original(name), Optics(CROP, D, "free")))
            k = auto.lens(525, 525, (640, 360))
            emit(
                name,
                "nominal",
                measure(*prepare(name, nominal=True), Optics(k, np.zeros(5), "fixed")),
            )
        return
    rooms = [
        f"{room}!{ROOMS[i - 1]}-{side}-{mode}"
        for i, room in enumerate(ROOMS)
        for side, mode in [(0, "day"), (2, "ir")]
    ]
    places = [f"{ROOMS[i % len(ROOMS)]}!{name}" for i, name in enumerate(REAL[:6])]
    if group in ("rooms", "places"):
        for name in rooms if group == "rooms" else places:
            data = original(name)
            if group == "rooms":
                f = 247 if "-0-" in name else 287
                k = auto.lens(f, f, (640, 360))
                k[:2, 2] += [4, -3]
                dist = np.array([-0.135, 0.025, 0.0006, -0.0004, 0])
            else:
                k, dist = CROP, D
            for mode in ("fixed", "band", "range"):
                emit(
                    name,
                    mode,
                    measure(*data, Optics(k, np.zeros(5) if mode == "range" else dist, mode)),
                )
        return
    for name in cases() + DEVELOPMENT[:8] + rooms + places:
        emit(name, "free", measure(*original(name), Optics(CROP, D, "free")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "group", choices=("wall", "public", "dense", "fallback", "baseline", "rooms", "places")
    )
    run(parser.parse_args().group)
