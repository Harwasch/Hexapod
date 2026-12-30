"""Live compare including the server's picture check. Only the database read is staged."""

import itertools
import json
import math
import multiprocessing
import os
import resource
import sys
import time
from dataclasses import replace
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import UUID

import cv2
import numpy as np
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from buildup.geometry import Frame
from sim.holdout import layout
from sim.lidar import LENS, returns
from sim.places import K
from sim.room import Box, look
from sim.tapo import baseline, lighting

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "apps/api"))
from app.services import place_check  # type: ignore[import-not-found]
from app.services import place_graph as graph
from app.services import relocalize as live

KINDS = ("ordinary", "sparse", "repeat", "chair", "moved", "replace", "night", "cast")
WRONG = ("printed", "layout", "floor")
CROSS = list(itertools.combinations(("desk", "desk2", "xyz", "room"), 2))
TRIALS = [
    (kind, 61001 + 100 * i + j) for i, kind in enumerate(WRONG) for j in range(40 if i == 0 else 20)
]
TRIALS += [(kind, 62001 + 100 * i + j) for i, kind in enumerate(KINDS) for j in range(16)]
TRIALS += [("public", 63001 + i) for i in range(len(CROSS))]
REPEATS = [
    (kind, base + 100 * i + j)
    for base in (65001, 66001)
    for i, kind in enumerate(KINDS)
    for j in range(16)
]


def model(kind, seed, new, width):
    boxes = layout(seed)
    if kind == "repeat":
        boxes = boxes[:5] + [
            Box("cabinet", (x, 0.8, -1.45), (0.85, 1.6, 0.8), 0xB49060) for x in range(-3, 4)
        ]
    moved = {"chair": ["chair"], "moved": ["chair", "book"]}.get(kind, [])
    for i, box in enumerate(boxes):
        if new and box.name in moved:
            step = (-0.65, 0, 0.4) if box.name == "chair" else (0.35, 0, 0)
            boxes[i] = replace(box, center=tuple(np.add(box.center, step)))
        elif (
            new and kind == "replace" and box.name in ("sofa", "cushion", "chair", "table", "book")
        ):
            boxes[i] = replace(
                box,
                center=tuple(np.add(box.center, [0.4, 0, 0.3])),
                size=tuple(np.multiply(box.size, [0.8, 1.15, 0.9])),
                color=0x886044,
            )
    other = new and kind in WRONG
    mesh = baseline(seed + 1000 * other, boxes=boxes)
    textures = mesh.texture.reshape(len(boxes), 256, 256, 3)
    if kind == "sparse":
        textures[:5] = textures[:5].mean(axis=(1, 2), keepdims=True)
    if kind == "repeat":
        textures[6:] = textures[5]
    if other and kind in ("printed", "floor") or new and kind == "replace":
        alt = baseline(seed if other else seed + 1000, boxes=boxes).texture.reshape(textures.shape)
        for i, box in enumerate(boxes):
            if (other and (box.name in ("rug", "art") or kind == "floor" and i == 0)) or (
                not other and box.name in ("sofa", "cushion", "chair", "table", "book")
            ):
                textures[i] = alt[i]
    mesh.triangles *= [width / 7, 1, width / 7]
    return mesh


def walk(kind, seed, visit, count, width, overlap, rng):
    new = visit == 0
    mesh = model(kind, seed, new, width)
    phase = rng.uniform(-0.2, 0.2)
    start, end = (-2.15, 2.15)
    if overlap in ("partial", "narrow"):
        start = 0.55 if overlap == "narrow" else -0.6
    if overlap == "inside" and new:
        start, end = -0.4, 0.4
    for i, x in enumerate(np.linspace(start, end, count)):
        if new:
            x = -x
        scale = width / 7
        eye = ((x + phase) * scale, 1.6 + 0.09 * math.sin(i + phase), (2.15 + phase / 2) * scale)
        camera = look(eye, (0.27 * x * scale, 1.1, -1.4 * scale))
        rgb, z = mesh.render(np.array(camera), K, (640, 360))
        if new:
            rgb = lighting(rgb)
            if kind == "cast":
                rgb = rgb * [0.65, 1, 1.3]
            if kind == "night":
                rgb = rgb * np.linspace(0.18, 0.55, 640)[None, :, None]
        rgb = np.clip(rgb + rng.normal(0, 3, rgb.shape), 0, 255).astype(np.uint8)
        grid, _ = returns(
            cv2.resize(z, (80, 60), interpolation=cv2.INTER_NEAREST_EXACT) * 1000, rgb, rng
        )
        yield live.matrix(list(camera)), rgb, grid, LENS


def tum(name):
    root = Path(os.environ["TUM_DATA"]) / f"rgbd_dataset_freiburg1_{name}"
    gt = np.loadtxt(root / "groundtruth.txt")
    depth = sorted((root / "depth").glob("*.png"))
    stamps = np.array([float(p.stem) for p in depth])
    rgb = [
        p
        for p in sorted((root / "rgb").glob("*.png"))
        if np.min(abs(stamps - float(p.stem))) <= 1 / 30
    ]
    k = np.array([[517.3, 0, 318.6], [0, 516.5, 255.3], [0, 0, 1.0]])
    maps = cv2.initUndistortRectifyMap(
        k, np.array([0.2624, -0.9531, -0.0054, 0.0026, 1.1633]), None, k, (640, 480), cv2.CV_32FC1
    )
    for i in np.linspace(0, len(rgb) - 1, min(len(rgb), 40)).round().astype(int):
        t = float(rgb[i].stem)
        z = cv2.imread(str(depth[np.argmin(abs(stamps - t))]), -1)
        z = cv2.remap(z, *maps, cv2.INTER_NEAREST)
        grid = cv2.resize(z, (160, 120), interpolation=cv2.INTER_NEAREST_EXACT) // 5
        image = cv2.cvtColor(cv2.imread(str(rgb[i])), cv2.COLOR_BGR2RGB)
        pose = live.matrix(gt[np.argmin(abs(gt[:, 0] - t)), 1:].tolist()) @ place_check.FLIP
        pose[:3] = Rotation.from_euler("x", -90, degrees=True).as_matrix() @ pose[:3]
        yield (
            pose,
            cv2.remap(image, *maps, cv2.INTER_LINEAR),
            grid,
            np.array([517.3, 516.5, 319.1, 255.8]) / [640, 480, 640, 480],
        )


def room_width(i, variant):
    return (2.5, 5, 7, 12)[(i // 4 + i + variant) % 4]


def revisits(bases):
    return [
        (kind, base + 100 * index + i)
        for base in bases
        for index, kind in enumerate(KINDS)
        for i in range(16)
        if room_width(i, index) > 2.5 or (base == 80001 and i // 4 == index % 4)
    ]


def photos(job):
    kind, seed = job[:2]
    i = (seed - 1) % 100
    variant = (seed // 100) % 10
    count = (40, 18, 8, 4)[i // 4] if kind in KINDS else 18
    bend = (0, 30, 80, 150)[i % 4] if kind in KINDS else 0
    width = room_width(i, variant) if kind in KINDS else 7
    overlap = (
        ("full", "partial", "narrow", "inside")[(i + 2 * (i // 4) + variant // 2) % 4]
        if kind in KINDS
        else "full"
    )
    if len(job) > 2:  # Timings include the budget.
        count = 40
    scans = []
    for visit in range(12 if seed in (64002, 64004) else 2):
        rng = np.random.default_rng([seed, visit])
        basis = graph.at(rng.uniform(-3, 3, 3), rng.uniform(-math.pi, math.pi))
        drift = rng.normal(size=3)
        drift *= 0.024 / np.linalg.norm(drift)
        turn = rng.uniform(-0.008, 0.008)
        samples = (
            tum(CROSS[i][1 - visit])
            if kind == "public"
            else walk(kind, seed, visit, count, width, overlap, rng)
        )
        images = list(samples)
        scan = []
        for j, (camera, rgb, z, k) in enumerate(images):
            t = j / (len(images) - 1)
            camera[:3, 3] += t * drift + rng.normal(0, 0.002, 3)
            if visit == 0:
                camera[0, 3] += t * bend / 1000
            camera[:3, :3] = Rotation.from_euler("y", turn * t).as_matrix() @ camera[:3, :3]
            pose = live.pose_of(basis @ camera)
            scan.append((pose, Frame("sim", j, np.array(pose), k, z, rgb).patch()))
        scans.append(scan)
    return scans, {
        "kind": kind,
        "seed": seed,
        "width": width,
        "overlap": overlap,
        "bend": bend,
        "n": list(map(len, scans)),
    }


def wide(pair, shifted):
    radius = 2 + np.ceil(max(pair.focal) * live.AGREE_M / np.maximum(0.15, pair.z)).astype(int)
    for n, score, _ in pair.peaks(pair.xy, radius, 0):
        yield n, score


def rules(evaluate):
    # Each pass sees the very same live fit. Only the development run uses alternatives.
    with patch.object(place_check, "check", partial(place_check._review, shifted=False)):
        a = int(bool(evaluate()))
        with patch.object(place_check._Pair, "scores", wide):
            b = int(bool(evaluate()))
    with patch.object(place_check, "check", partial(place_check._review, shifted=True)):
        shifted = int(bool(evaluate()))
    return {"A": a, "B": b, "shifted": shifted, "C": a and shifted}


def measure(job, *, compare=False):
    scans, data = photos(job)
    visits = [
        SimpleNamespace(
            id=UUID(int=i + 1),
            sensor_id=UUID(int=i + 1),
            scene_group=None,
            scene_id=UUID(int=0),
            pose=[0, 0, 0, 0, 0, 0, 1],
            started_at=i,
            stopped_at=i + 1,
            deleted_at=None,
            result="approximate",
            placement="approximate",
        )
        for i in range(len(scans))
    ]
    db = MagicMock()
    db.scalar.return_value = 1
    db.get.return_value = visits[0]
    db.scalars.return_value = [s.sensor_id for s in visits]
    views = {}

    def read(*_):
        for visit, scan in zip(visits, scans, strict=True):
            views[visit.id] = []
            for photo in scan:
                try:
                    views[visit.id].append(graph.ObservedView.read(*photo))
                except (OSError, ValueError):  # scan_views skips unusable or empty grids
                    data["skipped_views"] = data.get("skipped_views", 0) + 1
        return views

    fits = []

    def capture(f):
        def run(*args):
            result = f(*args)
            if result:
                fits.append(result)
            return result

        return run

    actual = graph._check_pictures

    def timed(*args):
        import threading

        stop = threading.Event()

        def rss():
            return int(Path("/proc/self/statm").read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE")

        samples = [rss()]

        def watch():
            while not stop.wait(0.001):
                samples.append(rss())

        thread = threading.Thread(target=watch)
        thread.start()
        start = time.monotonic()
        try:
            return actual(*args)
        except Exception as ex:
            data["failure"] = type(ex).__name__
            raise
        finally:
            data["check"] = time.monotonic() - start
            stop.set()
            thread.join()
            samples.append(rss())
            data["extra"] = (max(samples) - samples[0]) / 1e6

    def review(*args):
        if len(job) > 2:
            return timed(*args)
        if compare:
            data["rules"] = rules(lambda: actual(*args))
            return {}
        counts = place_check._counts

        def observe(votes):
            result = counts(votes)
            data.setdefault("passes", []).append(result)
            return result

        with patch.object(place_check, "_counts", observe):
            return actual(*args)

    budget = job[2] if len(job) > 2 else graph.BUILT_BUDGET_S
    with (
        patch.object(graph, "place_scans", return_value=visits),
        patch.object(graph, "_refused_and_existing", return_value=(set(), set())),
        patch.object(graph, "scan_views", read),
        patch.object(graph, "solve", capture(live.solve)),
        patch.object(graph, "agree", capture(live.agree)),
        patch.object(graph, "_check_pictures", review),
    ):
        start = time.monotonic()
        result = graph.compare(db, visits[0].scene_id, visits[0].id, budget_s=budget)
        elapsed = time.monotonic() - start
    data.update(
        budget=budget,
        total=elapsed,
        live=len(result.candidates),
        held=len(result.contradictions),
        peak=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 0.001024,
        skipped=sum("skipped" in x for x in result.tried),
    )
    if compare:
        del data["held"]
        if result.candidates and "rules" not in data:
            raise RuntimeError("Incomplete paired comparison")
        if job[0] == "public" and fits and not result.candidates:
            a, b = views.values()
            data["candidate"] = rules(
                lambda: place_check.check(
                    a, b, fits[-1].transform, time.monotonic() + place_check.BUDGET_S
                )
            )
    return data


if __name__ == "__main__":
    cases: dict[str, list[tuple[str, int] | tuple[str, int, int]]] = {
        "dev": [
            *(
                (kind, 60001 + i)
                for i, kind in enumerate(("ordinary", "printed", "floor", "night"))
            ),
            *TRIALS,
            *REPEATS,
        ],
        "fresh": [
            *(("printed", seed) for seed in range(70001, 70061)),
            *(("floor", seed) for seed in range(72001, 72021)),
            *revisits([80001, 83001, 86001]),
        ],
        "reserve": [*revisits([89001])],
        "timing": [
            *(("timing", seed, budget) for seed in (64001, 64002) for budget in (20, 300)),
            ("printed", 64003, 300),
            ("printed", 64004, 300),
        ],
    }
    jobs = cases[sys.argv[1]]
    with multiprocessing.get_context("fork").Pool(
        1 if sys.argv[1] == "timing" else 4, maxtasksperchild=1
    ) as pool:
        for row in pool.imap_unordered(partial(measure, compare=sys.argv[1] == "dev"), jobs):
            print(json.dumps(row), flush=True)
