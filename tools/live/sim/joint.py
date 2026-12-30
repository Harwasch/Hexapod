"""Frozen comparisons on simulated rooms and read-only public TUM RGB-D sequences."""

from __future__ import annotations

import argparse
import itertools
import json
import math
import multiprocessing
import resource
import sys
from dataclasses import dataclass, replace
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import UUID

import cv2
import numpy as np
from scipy.spatial import cKDTree  # type: ignore[import-untyped]
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from buildup.geometry import Frame
from sim.holdout import layout
from sim.lidar import LENS, returns
from sim.places import K
from sim.room import Box, look
from sim.tapo import baseline, lighting

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "apps/api"))
from app.services import joint_solve, place_graph, relocalize  # type: ignore[import-not-found]


@dataclass(frozen=True)
class Case:
    name: str
    seed: int
    views: int = 18
    visits: int = 2
    rgb_only: bool = False
    bend_mm: int = 0
    sequences: tuple[str, ...] = ()


# Frozen before the first run. Never pick pairs, retry seeds or set gates from FINAL.
FALSIFIERS = (
    Case("bend60", 18031),
    Case("bend80", 18032),
    Case("scale", 18033),
    Case("alike", 18034),
    Case("furniture", 18035),
    Case("narrow", 18036),
)
DEVELOPMENT = FALSIFIERS + (
    Case("walk", 18037, 40),
    Case("spot", 18038),
    Case("wrong", 18039),
    Case("rgb", 18040),
    Case("ten", 18041, 12, 10),
    Case("desk", 18042),
    Case("corridor", 36001, 40, 3),
)
FINAL = (
    Case("bend70", 27181),
    Case("scale", 27182),
    Case("alike", 27183),
    Case("furniture", 27184),
    Case("narrow", 27185),
    Case("walk", 27186, 40),
    Case("spot", 27187),
    Case("wrong", 27188),
    Case("rgb", 27189),
    Case("ten", 27190, 40, 10),
    Case("desk2", 27191, 14),
    Case("xyz", 27192, 14),
    Case("plant", 27193, 10),
    Case("room", 27194, 10),
)

PLANTED = tuple(
    Case(name, seed + i)
    for name, seed, count in (("ordinary", 31001, 6), ("sparse", 32001, 3), ("repeated", 33001, 3))
    for i in range(count)
)
NEGATIVES = tuple(
    Case(name, seed + i) for name, seed in (("shared", 34001), ("layout", 35001)) for i in range(20)
)
SIZES = (20, 30, 40, 60, 80, 150)
TUM = ("desk", "desk2", "xyz", "room", "plant")
CROSS = tuple(
    Case("cross", 41001 + i, 40, sequences=pair)
    for i, pair in enumerate(
        [*itertools.combinations(TUM[:4], 2), *((a, "plant") for a in TUM[:4])]
    )
)
KINDS = ("ordinary", "sparse", "repeated", "moved", "lighting")
REVISITS = tuple(Case(name, 43001 + 100 * j + i) for j, name in enumerate(KINDS) for i in range(6))
BENDS = tuple(replace(case, bend_mm=mm) for case in REVISITS[:6] for mm in (30, 60, 150))
RGB = tuple(
    Case(name, start + 100 * j + i, rgb_only=True)
    for start, kinds, n in (
        (44001, KINDS, 4),
        (45001, ("shared", "realistic", "layout", "unrelated"), 15),
    )
    for j, name in enumerate(kinds)
    for i in range(n)
)
REALISTIC = tuple(Case("realistic", 42001 + i) for i in range(20))
DATA = Path.home() / ".cache/tapo-bridge-tools/place-data"


def simulate(case: Case, visit: int, rng: np.random.Generator, surfaces):
    last = visit == case.visits - 1
    boxes = layout(case.seed + (1000 if last and case.name == "unrelated" else 0))
    if last and case.name == "moved":
        for j, box in enumerate(boxes):
            if box.name in ("chair", "book"):
                offset = (-0.65, 0, 0.4) if box.name == "chair" else (0.35, 0, 0)
                boxes[j] = replace(box, center=tuple(np.add(box.center, offset).tolist()))
    if case.name == "furniture":
        # A single strongly textured cabinet occupies much of the central image.
        boxes.append(Box("cabinet", (0.45 if last else -0.45, 1, -0.27), (2.8, 2, 0.36), 0xB49060))
    if case.name == "repeated":
        boxes = boxes[:5] + [
            Box("cabinet", (x, 0.8, -1.45), (0.85, 1.6, 0.8), 0xB49060) for x in range(-3, 4)
        ]
    if case.name == "corridor":
        boxes = [
            box
            for x in range(-30, 31, 3)
            for box in (
                Box("wall", (x, 1.5, -2), (3, 3, 0.08), 0xCDD5D3),
                Box("floor", (x, -0.06, 0), (3, 0.12, 5.6), 0xAC876E),
                Box("cabinet", (x, 0.65, -1.5), (1, 1.3, 0.8), 0xB49060),
            )
        ]
    other = last and case.name in ("wrong", "alike", "shared", "layout", "realistic", "unrelated")
    room = baseline(case.seed + 1000 * other, boxes=boxes)
    if case.name == "sparse":
        for j in range(5):
            tile = room.texture[j * 256 : (j + 1) * 256]
            tile[:] = np.mean(tile, axis=(0, 1))
    if case.name == "repeated":
        for j in range(6, len(boxes)):
            room.texture[j * 256 : (j + 1) * 256] = room.texture[5 * 256 : 6 * 256]
    if other and case.name in ("alike", "shared", "realistic"):
        # Shared floor, rug and one picture, identical layout and furniture.
        twin = baseline(case.seed, boxes=boxes)
        layers = (0, 3, 4, 15) if case.name == "alike" else (0, 3, 4, 15, 16, 17, 18)
        for j in layers:
            if j == 0 and case.name == "realistic":
                continue
            room.texture[j * 256 : j * 256 + 256] = twin.texture[j * 256 : j * 256 + 256]
    if other and case.name in ("wrong", "unrelated"):
        room.triangles *= [1.4, 0.8, 1.3]
    phase = rng.uniform(-0.3, 0.3)
    for i, x in enumerate(np.linspace(-2.15, 2.15, case.views)):
        if visit % 2:
            x = -x
        eye: tuple[float, float, float] = (
            x + phase,
            1.6 + 0.09 * math.sin(i + phase),
            2.15 + phase / 2,
        )
        target: tuple[float, float, float] = (0.27 * x, 1.1, -1.4)
        if case.name == "corridor":
            start, end = ((-30, 5), (-5, 30), (30, -30))[visit]
            corridor_x = start + (end - start) * i / (case.views - 1)
            eye = (corridor_x, eye[1], eye[2])
            target = (corridor_x, 1.1, -1.4)
        if case.name == "spot":
            eye = (phase, 1.6, 2.15)
            target = (x, 1.1, -1.4)
        if case.name == "narrow" and last and i < case.views - 3:
            target = (-3.4, 1.3, 1.1)
        pose = look(eye, target)
        rgb, z = room.render(np.array(pose), K, (640, 360))
        if last:
            rgb = lighting(rgb)
            if case.name == "lighting":
                shade = np.linspace(0.45, 1.25, rgb.shape[1])
                rgb = np.clip(rgb * shade[None, :, None] * [0.85, 1, 1.15] + 10, 0, 255)
            if 43001 <= case.seed <= 43006:
                y, x = np.mgrid[8:360:16, 8:640:16]
                rays = np.stack(
                    ((x - K[0, 2]) / K[0, 0], (y - K[1, 2]) / K[1, 1], np.ones_like(x)), axis=2
                )
                valid = (z[y, x] > 0) & (z[y, x] < 10)
                surfaces.append(rays[valid] * z[y, x][valid, None])
        rgb = np.clip(rgb + rng.normal(0, 3, rgb.shape), 0, 255).astype(np.uint8)
        depth, _ = returns(
            cv2.resize(z, (80, 60), interpolation=cv2.INTER_NEAREST_EXACT) * 1000, rgb, rng
        )
        yield relocalize.matrix(list(pose)), rgb, depth, LENS, (0.0, 0.0)


def tum(case: Case, visit: int):
    sequence = case.sequences[visit] if case.sequences else case.name
    root = DATA / f"rgbd_dataset_freiburg1_{sequence}"
    gt = np.loadtxt(root / "groundtruth.txt")
    rgb = sorted((root / "rgb").glob("*.png"))
    depth = sorted((root / "depth").glob("*.png"))
    stamps = np.array([float(f.stem) for f in depth])
    # Non-overlapping arcs. Sparse sequences use the first and last available windows.
    if case.sequences:
        # The opening RGB frames of desk predate the depth stream. Never attach
        # a stale range image more than a nominal frame interval away.
        rgb = [p for p in rgb if np.min(abs(stamps - float(p.stem))) <= 1 / 30]
        files = [
            rgb[i]
            for i in np.linspace(0, len(rgb) - 1, min(len(rgb), case.views)).round().astype(int)
        ]
    elif case.name == "desk":
        first = (50, 350)[visit]
        files = rgb[first : first + 8 * case.views : 8]
    else:
        assert len(rgb) > 2 * case.views
        files = rgb[-case.views :] if visit else rgb[: case.views]
    assert len(files) == case.views or case.sequences
    for path in files:
        stamp = float(path.stem)
        j = np.argmin(abs(stamps - stamp))
        row = gt[np.argmin(abs(gt[:, 0] - stamp))]
        clock: tuple[float, ...] = (abs(stamps[j] - stamp), abs(row[0] - stamp))
        if case.sequences:
            k = int(np.clip(np.searchsorted(gt[:, 0], stamp), 1, len(gt) - 1))
            clock = (*clock, float(np.linalg.norm(gt[k, 1:4] - gt[k - 1, 1:4])))
        pose = relocalize.matrix(row[1:].tolist()) @ joint_solve.FLIP
        pose[:3] = Rotation.from_euler("x", -90, degrees=True).as_matrix() @ pose[:3]
        bgr = cv2.imread(str(path))
        assert bgr is not None
        image = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        z = cv2.imread(str(depth[j]), cv2.IMREAD_UNCHANGED)
        assert z is not None
        grid = cv2.resize(z, (160, 120), interpolation=cv2.INTER_NEAREST_EXACT) // 5
        yield (
            pose,
            image,
            grid,
            np.array([525 / 640, 525 / 480, 0.5, 0.5]),
            clock,
        )


def observations(case: Case, surfaces):
    scans, frames, clocks, centres, survey = [], [], [], [], []
    for visit in range(case.visits):
        rng = np.random.default_rng([case.seed, visit])
        basis = np.eye(4)
        basis[:3, :3] = Rotation.from_euler("y", rng.uniform(-math.pi, math.pi)).as_matrix()
        basis[:3, 3] = rng.uniform(-3, 3, 3)
        frames.append(basis)
        # Old visits have already been placed in the founding frame.
        old = visit < case.visits - 1
        origin = frames[0] if old else basis
        drift = rng.normal(size=3)
        drift *= 0.024 / np.linalg.norm(drift)
        turn = rng.uniform(-0.008, 0.008)
        scan = []
        stream = (
            list(tum(case, visit))
            if case.name in TUM or case.sequences
            else simulate(case, visit, rng, surfaces)
        )
        n = len(stream) if case.sequences else case.views
        for i, (camera, rgb, z, k, clock) in enumerate(stream):
            survey.append(camera @ joint_solve.FLIP)
            clocks.append(clock)
            if not old:
                centres.append(camera[:3, 3])
            reported = camera.copy()
            fraction = i / (n - 1)
            reported[:3, 3] += drift * fraction + rng.normal(0, 0.002, 3)
            reported[:3, :3] = (
                Rotation.from_euler("y", fraction * turn).as_matrix() @ camera[:3, :3]
            )
            if case in PLANTED:
                reported = camera.copy()
            if not old and case.name.startswith("bend"):
                reported[0, 3] += fraction * int(case.name[4:]) / 1000
            if not old:
                reported[0, 3] += fraction * case.bend_mm / 1000
            measured = old or (case.name not in ("rgb", "scale") and not case.rgb_only)
            if not old and case.name == "scale":
                # An inferred track and inferred depths both 20% too large.
                z = np.rint(z * 1.2).astype(np.uint16)
                reported[:3, 3] *= 1.2
            if not old and (case.name == "rgb" or case.rgb_only):
                z = np.zeros_like(z)
            pose = relocalize.pose_of(origin @ reported)
            frame = Frame("sim", i, np.array(pose), k, z, rgb)
            scan.append(joint_solve.Photo(pose, frame.patch(), measured, measured))
        scans.append(scan)
    return scans, frames, np.mean(centres, axis=0), np.max(clocks, axis=0) * 1000, np.array(survey)


def live(scans):
    """Only the DB reads are replaced. Compare, shortlist, solve, agree and graph are real."""
    place = UUID(int=0)
    visits = [
        SimpleNamespace(
            id=UUID(int=i + 1),
            scene_id=place,
            deleted_at=None,
            started_at=i,
            stopped_at=i + 1,
            sensor_id=i + 1,
            pose=[0, 0, 0, 0, 0, 0, 1],
        )
        for i in range(len(scans))
    ]
    views = {}
    for visit, scan in zip(visits, scans, strict=True):
        views[visit.id] = []
        for photo in scan:
            try:
                views[visit.id].append(relocalize.View.read(photo.pose, photo.patch))
            except ValueError:
                continue
    db = Mock()
    db.scalar.return_value = 1
    db.get.return_value = visits[-1]
    key = visits[-1].id
    fits = []

    def capture(function):
        def call(*args):
            fit = function(*args)
            if fit is not None:
                fits.append(fit)
            return fit

        return call

    with (
        patch.object(place_graph, "solve", capture(relocalize.solve)),
        patch.object(place_graph, "agree", capture(relocalize.agree)),
        patch.object(place_graph, "place_scans", return_value=visits),
        patch.object(place_graph, "scan_views", return_value=views),
        patch.object(place_graph, "_refused_and_existing", return_value=(set(), set())),
    ):
        comparison = place_graph.compare(db, place, key, budget_s=math.inf)
    edges = [
        place_graph.Edge(key, c.other, place_graph.flatten(c.relative), *c.sigma, "vision")
        for c in comparison.candidates
    ]
    if not edges:
        return None, [], fits
    fixed = {v.id: np.eye(4) for v in visits[:-1]}
    return (
        place_graph.optimise(fixed, [key], {key: np.eye(4)}, edges)[key],
        [c.stats for c in comparison.candidates],
        fits,
    )


def area_truth(data, frames, transform, bend, views):
    """Check the exact points and timestamps used for the claim in the fixed survey."""
    points = data.held.xyz[:, 0]
    labels = joint_solve.joint_check.assign(points, data.centres)
    source = relocalize.apply(np.linalg.inv(frames[0]), points)
    source[:, 0] += bend * (data.held.camera[:, 1] % views) / (views - 1)
    error = np.linalg.norm(relocalize.apply(transform @ frames[-1], source) - points, axis=1)
    return [float(max(error[labels == i], default=math.inf)) * 1000 for i in range(3)]


def details(verdict):
    return [
        {
            "estimate_mm": round(a.estimate_mm, 3),
            "disagree": round(100 * a.disagreement, 2),
            "coherent": a.coherent,
            "count": a.count,
            "texture": [a.agreeing, a.compared],
            "passed": a.status == "relative pass",
            "pixels": round(a.pixels, 2),
            "leave": round(a.leave_out_m * 1000, 2),
            "measured": round(a.displacement_m * 1000, 2),
        }
        for a in verdict.areas
    ]


def planted(case):
    scans, frames, centre, _, _ = observations(case, [])
    original = frames[0] @ np.linalg.inv(frames[-1])
    base = joint_solve.solve(scans, None)
    trials = []

    def score(kind, size, axis, result, candidate):
        data = result.evidence
        if data is None:
            trials.append(
                {
                    "kind": kind,
                    "size": size,
                    "axis": axis,
                    "reason": result.verdict.reason,
                    "areas": [],
                    "better": False,
                }
            )
            return
        verdict = joint_solve.joint_check.check(data, candidate, original)
        truth = area_truth(
            data, frames, candidate, size / 1000 if kind == "bend" else 0, case.views
        )
        better = verdict.propose
        if kind == "bend":
            judge = joint_solve.joint_check
            poses = np.array(
                [relocalize.matrix(p.pose) @ joint_solve.FLIP for scan in scans for p in scan]
            )
            held = data.held
            ids = held.camera[:, 1]
            xyz = held.xyz.copy()
            correction = poses[ids] @ np.linalg.inv(data.poses[ids])
            xyz[:, 1] = (correction[:, :3, :3] @ xyz[:, 1, :, None])[:, :, 0] + correction[:, :3, 3]
            old = judge.errors(replace(held, xyz=xyz), poses, data.lens, original)[0]
            distance = judge.errors(held, data.poses, data.lens, candidate)[0]
            gain, uncertainty = judge.paired_gain(data, old, distance)
            better = bool(verdict.same_place and gain > uncertainty)
        areas = details(verdict)
        for area, error, measured in zip(areas, truth, verdict.areas, strict=True):
            area.update(truth=round(error, 3), low=bool(error > measured.estimate_mm))
        trials.append(
            {
                "kind": kind,
                "size": size,
                "axis": axis,
                "reason": verdict.reason,
                "areas": areas,
                "better": better,
                "bent_win": verdict.propose,
            }
        )

    score("control", 0, "", base, original)
    for mm in SIZES:
        for direction, vector in zip(("x", "y", "z"), np.eye(3), strict=True):
            for sign in (-1, 1):
                shift = np.eye(4)
                shift[:3, 3] = sign * vector * mm / 1000
                score(
                    "shift",
                    mm,
                    ("-" if sign < 0 else "+") + direction,
                    base,
                    frames[0] @ shift @ np.linalg.inv(frames[-1]),
                )
    for angle in (0.5, 1, 2):
        for sign in (-1, 1):
            turn = np.eye(4)
            turn[:3, :3] = Rotation.from_euler("y", sign * angle, degrees=True).as_matrix()
            turn[:3, 3] = centre - turn[:3, :3] @ centre
            score(
                "yaw",
                angle,
                "-" if sign < 0 else "+",
                base,
                frames[0] @ turn @ np.linalg.inv(frames[-1]),
            )
    for mm in SIZES:
        changed = []
        for i, photo in enumerate(scans[-1]):
            pose = relocalize.matrix(photo.pose)
            pose[:3, 3] += frames[-1][:3, 0] * mm * i / (1000 * (case.views - 1))
            changed.append(replace(photo, pose=relocalize.pose_of(pose)))
        result = joint_solve.solve([scans[0], changed], None)
        score("bend", mm, "+x", result, result.candidate)
    return {"case": case.name, "seed": case.seed, "trials": trials}


def truth_overlap(scans, survey):
    clouds = []
    for scan, poses in zip(scans, np.split(survey, [len(scans[0])]), strict=True):
        samples = []
        for photo, pose in zip(scan, poses, strict=True):
            grid = np.frombuffer(photo.patch, "<u2", 160 * 120, 24).reshape(120, 160)
            y, x = np.nonzero((grid >= 150) & (grid < 10000))
            rays = np.column_stack(
                (((x + 0.5) * 4 - 320) / 525, ((y + 0.5) * 4 - 240) / 525, np.ones(len(x)))
            )
            samples.append(relocalize.apply(pose, rays[::8] * grid[y, x][::8, None] / 1000))
        clouds.append(np.concatenate(samples))
    return [
        round(100 * float((cKDTree(b).query(a)[0] <= 0.05).mean()), 2)
        for a, b in (clouds, clouds[::-1])
    ]


def camera_errors(scans, frames, survey, surfaces, today, result):
    if today is None or result.candidate is None:
        return []
    adjusted = dict(result.trial_cameras)
    rows = []
    for i, (photo, points) in enumerate(zip(scans[-1], surfaces, strict=True), len(scans[0])):
        pose = relocalize.matrix(photo.pose)
        truth = frames[0] @ survey[i]
        actual = relocalize.apply(truth, points)
        row = [i in adjusted]
        for camera in (today @ pose, adjusted.get(i, result.candidate @ pose)):
            placed = camera @ joint_solve.FLIP
            centre = np.linalg.norm(placed[:3, 3] - truth[:3, 3])
            surface = np.linalg.norm(relocalize.apply(placed, points) - actual, axis=1)
            row.extend([float(centre) * 1000, (surface * 1000).round(4).tolist()])
        rows.append(row)
    return rows


def compare(case):
    surfaces = []
    scans, frames, centre, clocks, survey = observations(case, surfaces)
    start = perf_counter()
    today, stats, fits = live(scans)
    middle = perf_counter()
    result = joint_solve.solve(scans, today)
    end = perf_counter()
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024 / 1e6
    # Only scoring below here may inspect the hidden frame transforms and survey.
    different = (
        case.name in ("alike", "wrong", "shared", "layout", "realistic", "unrelated")
        or "plant" in case.sequences
    )
    bounds = ((-3.5, 3.5), (0.0, 2.9), (-2.8, 2.8))
    if case.name == "corridor":
        bounds = ((-30, 30), (0, 3), (-2, 2.8))
    if case.name in TUM or case.sequences:
        bounds = tuple((x - 1, x + 1) for x in centre)
    corners = np.array(list(itertools.product(*bounds)))

    def distances(delta, points):
        actual = relocalize.apply(delta @ frames[-1], points * (1.2 if case.name == "scale" else 1))
        return np.linalg.norm(actual - relocalize.apply(frames[0], points), axis=1) * 1000

    def error(delta):
        if delta is None or different:
            return "—"
        r = delta[:3, :3] @ frames[-1][:3, :3] @ frames[0][:3, :3].T
        deg = np.rad2deg(Rotation.from_matrix(r).magnitude())
        return f"{distances(delta, centre[None])[0]:.1f}/{max(distances(delta, corners)):.1f}/{deg:.2f}"

    v = result.verdict
    areas = details(v)
    held_stats = []
    if result.evidence and not different:
        data = result.evidence
        a, b = data.held.camera.T
        # Propagate one physical surface sample via each camera at its true time.
        scale = np.diag([1.2, 1.2, 1.2, 1.0]) if case.name == "scale" else np.eye(4)
        mapping = (
            result.candidate
            @ data.poses[b]
            @ scale
            @ np.linalg.inv(survey[b])
            @ survey[a]
            @ np.linalg.inv(data.poses[a])
        )
        points = data.held.xyz[:, 0]
        moved = (mapping[:, :3, :3] @ points[:, :, None])[:, :, 0] + mapping[:, :3, 3]
        labels = joint_solve.joint_check.assign(points, data.centres)
        displacement = 1000 * np.linalg.norm(moved - points, axis=1)
        truth = [float(max(displacement[labels == i], default=math.inf)) for i in range(3)]
        for area, value in zip(areas, truth, strict=True):
            area.update(truth=round(value, 2))
    if result.evidence and different and v.same_place:
        data = result.evidence
        d, p = joint_solve.joint_check.errors(data.held, data.poses, data.lens, result.candidate)
        keep = (d <= relocalize.AGREE_M) & (p <= 96)
        points = data.held.xyz[keep, 0]
        spread = np.linalg.svd(points - points.mean(0), compute_uv=False)[1] / np.sqrt(len(points))
        held_stats.append(
            {
                "inliers": int(keep.sum()),
                "fraction": float(keep.mean()),
                "rmsM": float(np.sqrt(np.mean(d[keep] ** 2))),
                "spreadM": float(spread),
            }
        )
    ends = []
    if case.name == "corridor":
        for delta in (today, result.candidate, result.placement):
            ends.append(
                None
                if delta is None
                else distances(delta, np.array([[-30, 1.6, 2.15], [30, 1.6, 2.15]]))
                .round(2)
                .tolist()
            )
    decision = "propose" if v.propose else ("keep" if today is not None else "refuse")
    veto = None
    if result.evidence is not None and today is not None:
        overlap = joint_solve.joint_check.surfaces(result.evidence, today)
        veto = any(s.veto == "contradicting region" for s in overlap)
    return {
        "pair": case.sequences,
        "counts": list(map(len, scans)),
        "overlap": truth_overlap(scans, survey) if case.sequences else [],
        "veto": veto,
        "bent": case.bend_mm,
        "camera_score": camera_errors(scans, frames, survey, surfaces, today, result)
        if surfaces
        else [],
        "fits": [[error(f.transform), f.stats] for f in fits],
        "case": case.name,
        "seed": case.seed,
        "views": case.views,
        "visits": case.visits,
        "live": today is not None,
        "live_error": error(today),
        "stats": stats,
        "held_stats": held_stats,
        "same": v.same_place,
        "decision": decision,
        "error": error(result.placement),
        "trial": error(result.candidate),
        "support": v.support,
        "tracks": v.tracks,
        "reason": v.reason,
        "areas": areas,
        "seconds": [round(middle - start, 2), round(end - middle, 2)],
        "peak": round(peak),
        "gain": round(1000 * v.improvement_m, 2),
        "uncertainty": round(1000 * v.uncertainty_m, 2),
        "source": result.seed,
        "clocks": clocks.round(2).tolist(),
        "ends": ends,
        "blocks": result.blocks,
        "cameras": len(result.cameras),
    }


def run(case: Case) -> str:
    return json.dumps(planted(case) if case in PLANTED else compare(case), separators=(",", ":"))


if __name__ == "__main__":
    groups = {
        "cross": CROSS,
        "realistic": REALISTIC,
        "revisits": REVISITS,
        "rgb": RGB,
        "bends": BENDS,
        "planted": PLANTED,
        "negatives": NEGATIVES,
        "development": DEVELOPMENT,
        "final": FINAL,
    }
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("group", choices=groups)
    args = parser.parse_args()
    with multiprocessing.get_context("fork").Pool(4, maxtasksperchild=1) as pool:
        for row in pool.imap_unordered(run, groups[args.group]):
            print(row, flush=True)
