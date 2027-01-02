"""Solve from the matches alone. Only after that solve may the phone judge it."""

from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack, closing, suppress
from pathlib import Path
from typing import Any

import numpy as np

import arkit_refine
import capture_bundle as bundle
import colmap4
import fill_depth
import global_sfm
import sfm
import true_scale
from contracts import StageContext

#: Measured on three scans. One mapper thread (212 s), four for adjustment and
#: triangulation. Keep the seed and both rounds of fresh points together.
SEED, THREADS, ROUNDS = 17, 4, 2
#: The machine has 8 GiB. Leave the stage and the original solve room to finish even
#: when the mapper or adjustment runs out. The mapper inherits this limit.
MEMORY = 5 * 1024**3


def strip_priors(source: Path, target: Path) -> None:
    """Snapshot even a WAL database. seed_model puts calibration here and poses in text."""
    uri = source.resolve().as_uri() + "?mode=ro"
    with (
        closing(sqlite3.connect(uri, uri=True)) as original,
        closing(sqlite3.connect(target)) as db,
    ):
        original.backup(db)
        with db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='pose_priors'").fetchone():
                db.execute("DELETE FROM pose_priors")
            for _, name, *_ in db.execute("PRAGMA table_info(images)").fetchall():
                if name.startswith("prior_") and name.isidentifier():
                    db.execute(f"UPDATE images SET {name}=NULL")  # noqa: S608


def adjust(pc: Any, model: Any) -> None:
    """Free every camera, point and the one lens. Downweight far misses."""
    options = pc.BundleAdjustmentOptions()
    options.refine_focal_length = True
    options.refine_principal_point = True
    options.refine_extra_params = True
    options.refine_sensor_from_rig = False
    options.ceres.use_gpu = False
    options.ceres.loss_function_type = pc.LossFunctionType.SOFT_L1
    options.ceres.loss_function_scale = 1.0
    options.ceres.solver_options.num_threads = THREADS
    options.ceres.solver_options.max_num_iterations = 100
    options.ceres.solver_options.function_tolerance = 1e-6
    pc.bundle_adjustment(model, options)
    model.update_point_3d_errors()


def solve(pc: Any, work: Path, frames: Path) -> None:
    """Only the photos and their clean matches enter this process."""
    database, raw = work / "clean.db", work / "raw"
    command = global_sfm.argv(
        colmap4.python(), database, frames, raw, random_seed=SEED, num_threads=1
    )
    env = dict(os.environ, OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1")
    subprocess.run(command, check=True, env=env)  # noqa: S603
    models = sorted(raw.glob("*/images.bin"))
    if not models:
        raise ValueError("no global reconstruction")
    first = max(models, key=lambda path: len(sfm.image_names(path))).parent
    model = arkit_refine.shared_camera(pc, pc.Reconstruction(first), work)
    registered = model.num_reg_images()
    adjust(pc, model)
    shared = work / "shared.db"
    arkit_refine.one_camera(pc, database, shared, model.cameras[1])
    for turn in range(ROUNDS):
        options = pc.IncrementalPipelineOptions()
        options.num_threads = THREADS
        options.random_seed = SEED
        options.fix_existing_frames = True
        options.ba_refine_focal_length = False
        options.ba_refine_principal_point = False
        options.ba_refine_extra_params = False
        options.ba_use_gpu = False
        folder = work / f"points{turn}"
        folder.mkdir()
        model = pc.triangulate_points(
            model,
            shared,
            frames,
            folder,
            clear_points=True,
            options=options,
            refine_intrinsics=False,
        )
        adjust(pc, model)
    pc.ObservationManager(model).filter_observations_with_negative_depth()
    if not model.num_points3D() or model.num_reg_images() != registered:
        raise ValueError("adjustment lost points or cameras")
    if not np.isfinite(model.cameras[1].params).all():
        raise ValueError("invalid lens")
    output = work / "adjusted"
    output.mkdir()
    model.write_binary(output)


#: Do not buy a steadier path by losing a stretch of photos. Count shared names.
MIN_SHARE = 0.95
#: Longer gaps compare drift rather than local steadiness.
MAX_GAP_S = 2.0
#: Measured on three scans, median/p90 mm: original 2.7/5.9, shared lens 2.7/5.8,
#: one lens per photo 4.3/10.1. Allow more scatter in the tail.
MEDIAN_RATIO, P90_RATIO = 1.15, 1.25
#: Keep a model that would pass the mesh stage above its refusal line. Even away
#: from that line, losing more than two percentage points suggests a bent path.
MIN_FIT, MAX_LOSS = 0.60, 0.02
LIMITS = {
    "minShare": MIN_SHARE,
    "maxGapS": MAX_GAP_S,
    "medianRatio": MEDIAN_RATIO,
    "p90Ratio": P90_RATIO,
    "minPairs": true_scale.JUDGED_PAIRS,
    "minFit": MIN_FIT,
    "maxLoss": MAX_LOSS,
}


def largest(poses: Path) -> int:
    """Cameras in the largest piece joined by actual point tracks."""
    groups = {i.id: {i.id} for i in sfm._read_images(poses / "images.bin")}
    points = sfm.read_points3d(poses / "points3D.bin")
    for index in range(len(points)):
        first, *rest = points.track_of(index)[:, 0]
        for other in rest:
            a, b = groups[first], groups[other]
            if a is not b:
                if len(a) < len(b):
                    a, b = b, a
                a.update(b)
                if len(a) == len(groups):
                    return len(a)
                for i in b:
                    groups[i] = a
    return max(map(len, groups.values()), default=0)


def motion(model: sfm.Model, rows: dict[str, Any]) -> dict[str, Any]:
    """Compare short moves after fitting this model once to the raw phone track."""
    times, phone = [], []
    for image in model.images:  # sfm reads in frame name order
        row = rows[image.name]
        times.append(row["timestamp"])
        pose = bundle.matrix(row.get("phoneTransform", row["transform"]), 4)
        r, t = bundle.world_to_camera(pose)
        phone.append(-r.T @ t)
    centres, track = model.centres(), np.array(phone)
    scale, rotation, _ = arkit_refine.align(centres, track)
    near = np.diff(times) <= MAX_GAP_S
    if not near.any() or scale <= 0:
        raise ValueError("no usable phone moves")
    delta = scale * np.diff(centres, axis=0) - np.diff(track, axis=0) @ rotation
    errors = np.linalg.norm(delta[near], axis=1) * 1000
    median, p90 = np.percentile(errors, [50, 90])
    return dict(
        registered=model.registered, moves=len(errors), medianMm=float(median), p90Mm=float(p90)
    )


def check(evidence: dict[str, Any]) -> str | None:
    """Use the same rules at publication and whenever metric poses are trusted."""
    try:
        old, new = evidence["baseline"], evidence["candidate"]
        shared = evidence["shared"]
        if (
            evidence.get("reason")
            or evidence["limits"] != LIMITS
            or type(evidence["lidar"]) is not bool
        ):
            return "invalid check limits or LiDAR evidence"
        counts = [
            shared,
            new["largest"],
            *(r[k] for r in (old, new) for k in ("registered", "moves")),
        ]
        if any(type(n) is not int for n in counts):
            return "invalid photo counts"
        for result in (old, new):
            if not 0 < result["moves"] < result["registered"]:
                return "no usable phone moves"
            if not 0 <= result["medianMm"] <= result["p90Mm"] < float("inf"):
                return "invalid phone motion"
        if (
            not 3 <= shared <= min(old["registered"], new["registered"])
            or shared < MIN_SHARE * old["registered"]
        ):
            return "too few shared photos"
        if new["largest"] != new["registered"]:
            return "disconnected cameras"
        lens = new["lens"]
        params = lens["params"]
        if (
            lens["model"] != "OPENCV"
            or set(params) != set(sfm.CAMERA_MODELS[4][1])
            or not np.isfinite(list(params.values())).all()
            or min(params["fx"], params["fy"]) <= 0
        ):
            return "invalid shared lens"
        if (
            new["medianMm"] > MEDIAN_RATIO * old["medianMm"]
            or new["p90Mm"] > P90_RATIO * old["p90Mm"]
        ):
            return "less steady against the phone"
        if evidence["lidar"]:
            for result in (old, new):
                fit = result["surfaces"]
                if (
                    type(fit["pairs"]) is not int
                    or fit["pairs"] < true_scale.JUDGED_PAIRS
                    or not 0 <= fit["within2cm"] <= 1
                ):
                    return "insufficient LiDAR comparison"
            before, after = old["surfaces"]["within2cm"], new["surfaces"]["within2cm"]
            if after < before - MAX_LOSS or (before >= MIN_FIT and after < MIN_FIT):
                return "worse LiDAR surface fit"
        elif "surfaces" in old or "surfaces" in new:
            return "inconsistent LiDAR evidence"
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return "incomplete photo camera evidence"
    return None


def judge(
    pc: Any, work: Path, baseline: Path, metadata: Path, threads: int, lidar: Path | None
) -> None:
    """Put the finished reconstruction in the published frame before measuring surfaces."""
    meta = json.loads(metadata.read_text())
    suffix = Path(meta["frames"][0]["name"]).suffix if meta.get("frames") else ".png"
    rows = {
        bundle.frame_name(r["index"], suffix): r
        for r in meta["arkit"]
        if r["trackingState"] == "normal"
    }
    old, raw = sfm.read_model(baseline), sfm.read_model(work / "adjusted")
    original, solved = old.by_name(), raw.by_name()
    shared = sorted(original.keys() & solved.keys())
    scale, rotation, translation = arkit_refine.align(
        np.array([solved[name].centre for name in shared]),
        np.array([original[name].centre for name in shared]),
    )
    if not 0 < scale < float("inf"):
        raise ValueError("invalid alignment")
    model = pc.Reconstruction(work / "adjusted")
    model.transform(pc.Sim3d(scale, pc.Rotation3d(rotation), translation))
    ready = work / "ready"
    ready.mkdir()
    model.write_binary(ready)
    for path in ready.iterdir():
        if path.name not in global_sfm.KEEP:
            path.unlink()
    (camera,) = raw.cameras
    evidence: dict[str, Any] = dict(
        baseline=motion(old, rows),
        candidate=dict(**motion(raw, rows), largest=largest(ready), lens=camera.to_dict()),
        shared=len(shared),
        limits=LIMITS,
        lidar=lidar is not None,
    )
    if lidar is not None:
        with np.load(lidar) as archive:
            planes = {k: archive[k] for k in archive.files if not k.startswith("~")}
        for name, poses in (("baseline", baseline), ("candidate", ready)):
            size = true_scale.measure(poses, planes, threads=threads)
            evidence[name]["surfaces"] = size.get("surfaces")
    report = dict(
        status="photos",
        photoCameras=evidence,
        lensEnabled=True,
        reprojectionBeforePx=old.mean_reprojection_error,
        reprojectionAfterPx=raw.mean_reprojection_error,
        observationsAfter=sum(i.points3d for i in raw.images),
        dropped=sorted(rows.keys() - solved.keys()),
        sim3=dict(scale=scale, rotation=rotation.tolist(), translation=translation.tolist()),
        corrections={
            i.name: dict(rawCentre=i.centre.tolist(), rawRotation=i.rotation.tolist())
            for i in raw.images
        },
    )
    (work / "report.json").write_text(json.dumps(report, allow_nan=False))


def main() -> None:
    import resource

    soft, hard = resource.getrlimit(resource.RLIMIT_AS)
    ceiling = min(n for n in (MEMORY, soft, hard) if n != resource.RLIM_INFINITY)
    resource.setrlimit(resource.RLIMIT_AS, (ceiling, ceiling))
    import pycolmap  # type: ignore[import-not-found,unused-ignore]

    if pycolmap.__version__ != global_sfm.PYCOLMAP_VERSION:
        raise ValueError("photo cameras require pycolmap 4.2.0")
    _, step, folder, *args = sys.argv
    if step == "solve":
        if len(args) > 1:
            # A tracked matcher picks pairs by phone poses. Match a private feature
            # database sequentially instead, leaving the normal tracked solve alone.
            command = sfm.matcher_argv(
                Path(folder) / "clean.db",
                matcher="sequential",
                overlap=10,
                num_threads=int(args[1]),
                vocab_tree=sfm.vocab_tree_path(),
            )
            subprocess.run(command, check=True)  # noqa: S603
        solve(pycolmap, Path(folder), Path(args[0]))
    elif step == "judge":
        baseline, metadata, threads, *lidar = args
        judge(
            pycolmap,
            Path(folder),
            Path(baseline),
            Path(metadata),
            int(threads),
            Path(lidar[0]) if lidar else None,
        )
    else:
        raise ValueError("unknown photo camera step")
    peak = max(
        resource.getrusage(who).ru_maxrss
        for who in (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN)
    )
    sys.stdout.write(f"{step} peak memory {peak / 1024**2:.1f} GiB\n")


#: One budget for mapping, adjustment and the comparison, including any overlap.
TIMEOUT_S = 20 * 60


def _start(work: Path, step: str, *args: str) -> subprocess.Popen[bytes]:
    command = [colmap4.python(), str(Path(__file__).resolve()), step, str(work), *args]
    env = dict(os.environ, OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1")
    with (work / f"{step}.log").open("wb") as log:
        return subprocess.Popen(  # noqa: S603
            command, env=env, start_new_session=True, stdout=log, stderr=subprocess.STDOUT
        )


def _last_line(work: Path, step: str) -> str:
    """What the child said last: a bare exit code does not explain a fallback."""
    with suppress(OSError):
        lines = (work / f"{step}.log").read_bytes()[-4000:].decode(errors="replace").split("\n")
        return next((line.strip() for line in reversed(lines) if line.strip()), "")
    return ""


def _stop(child: subprocess.Popen[bytes]) -> None:
    # GLOMAP may still be running even if its parent died.
    with suppress(ProcessLookupError):
        os.killpg(child.pid, signal.SIGKILL)
    child.wait()


def _cancel(child: subprocess.Popen[bytes]) -> None:
    if child.returncode is None:
        _stop(child)


def _wait(child: subprocess.Popen[bytes], deadline: float, work: Path, step: str) -> float:
    try:
        code = child.wait(timeout=deadline - time.monotonic())
    except subprocess.TimeoutExpired:
        _stop(child)
        raise TimeoutError(f"{step} timed out") from None
    if code:
        _stop(child)
        raise RuntimeError(f"{step} exited with code {code}: {_last_line(work, step)}")
    return time.monotonic()


class Attempt:
    """The normal solve owns the output until a complete replacement passes."""

    def __init__(self, ctx: StageContext, stack: ExitStack) -> None:
        self.ctx, self.stack = ctx, stack
        self.running: Future[float] | None = None
        self.reason = "no sequential matches"
        self.began = time.monotonic()

    def start(self, database: Path, out: Path, *, match: bool = False) -> None:
        self.began = time.monotonic()
        self.deadline = self.began + TIMEOUT_S
        try:
            self.work = Path(
                self.stack.enter_context(
                    tempfile.TemporaryDirectory(dir=out.parent, ignore_cleanup_errors=True)
                )
            )
            clean = self.work / "clean.db"
            strip_priors(database, clean)
            self.threads = int(self.ctx.param("threads", 4))
            extra = [str(self.threads)] if match else []
            pool = self.stack.enter_context(ThreadPoolExecutor(1))
            child = _start(self.work, "solve", str(self.ctx.input("frames")), *extra)
            # Unwind before the pool waits if the normal solve raises.
            self.stack.callback(_cancel, child)
            self.running = pool.submit(_wait, child, self.deadline, self.work, "solve")
        except Exception as error:
            self.reason = f"start failed ({type(error).__name__})"

    def choose(self, out: Path, baseline: dict[str, Any]) -> dict[str, Any]:
        evidence: dict[str, Any] = {}
        try:
            if self.running is None:
                raise RuntimeError(self.reason)
            solved = self.running.result()
            lidar = self.ctx.has_input(fill_depth.LIDAR)
            args = [str(out), str(self.ctx.input("frames_meta.json")), str(self.threads)]
            if lidar:
                args.append(str(self.ctx.input(fill_depth.LIDAR)))
            if time.monotonic() >= self.deadline:
                raise TimeoutError("comparison timed out")
            child = _start(self.work, "judge", *args)
            self.stack.callback(_cancel, child)
            _wait(child, self.deadline, self.work, "judge")
            report = json.loads((self.work / "report.json").read_text())
            if not isinstance(report["photoCameras"], dict):
                raise ValueError("missing photo camera evidence")
            evidence = report["photoCameras"]
            evidence.update(
                seconds=round(time.monotonic() - self.began, 2),
                solveSeconds=round(solved - self.began, 2),
            )
            reason = check(evidence)
            if reason:
                raise ValueError(reason)
            ready = self.work / "ready"
            model = sfm.read_model(ready)
            summary = dict(
                baseline,
                registered=model.registered,
                points3D=model.points3d,
                cameras=[c.to_dict() for c in model.cameras],
                images=[i.to_dict() for i in model.images],
                refinement=report,
            )
            names = {i["name"] for i in baseline["images"]}
            if (
                report["status"] != "photos"
                or evidence["shared"] != len(names.intersection(model.by_name()))
                or evidence["lidar"] != lidar
                or evidence["baseline"]["registered"] != baseline["registered"]
                or not arkit_refine.verified_summary(summary)
            ):
                raise ValueError("photo camera evidence does not match model")
            (ready / "poses.json").write_text(json.dumps(summary, allow_nan=False) + "\n")
            # Move whole directories on one filesystem. A failed rename restores
            # every original byte, including any files outside KEEP.
            saved = out.rename(self.work / "original")
            try:
                ready.rename(out)
            except BaseException:
                saved.rename(out)
                raise
            self.ctx.log(
                f"photo cameras: kept after {evidence['seconds']} s "
                f"(solve {evidence['solveSeconds']} s); {_last_line(self.work, 'judge')}"
            )
            return summary
        except Exception as error:
            reason = (
                str(error)
                if isinstance(error, (ValueError, RuntimeError, TimeoutError))
                else type(error).__name__
            )
            reason = " ".join(reason.split())[:200]
            self.ctx.log(f"photo cameras: keeping original ({reason})")
            evidence.update(reason=reason, seconds=round(time.monotonic() - self.began, 2))
            baseline["refinement"]["photoCameras"] = evidence
            return baseline


if __name__ == "__main__":
    main()
