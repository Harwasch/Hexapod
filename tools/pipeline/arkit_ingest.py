"""Bundle-only branches of the existing normalize and pose stages."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import struct
import subprocess
import tempfile
from collections import Counter
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from typing import Any

import imageio_ffmpeg
import numpy as np
from PIL import Image

import arkit_refine
import capture_bundle as bundle
import colmap4
import fill_depth
import frame_meta
import photo_cameras
import sfm
import tracked_pairs
import true_path
import true_scale
from contracts import StageContext, StageOutcome
from global_sfm import KEEP

MIN_TRACKED_FRAMES = 10


def _coverage(capture: bundle.Bundle, indices: list[int]) -> None:
    """Require views throughout the scan and distinct cameras, including on revisits."""
    end = capture.frames[-1]["timestamp"]
    bins = {min(4, int(5 * capture.frames[i]["timestamp"] / end)) for i in indices}
    if len(bins) != 5:
        raise ValueError("photos do not cover every fifth of the scan")
    poses = np.array([capture.frames[i]["transform"] for i in indices]).reshape(-1, 4, 4)
    # PhoneTrain's relaxed gates. trace(Ra.T @ Rb) = 1 + 2 cos(angle).
    rotations = poses[:, :3, :3].reshape(len(indices), 9)
    trace = rotations @ rotations.T
    centers = poses[:, :3, 3]
    distances = np.linalg.norm(centers[:, None] - centers[None, :], axis=2)
    close = (distances < 0.03) & (trace > 1 + 2 * np.cos(np.deg2rad(3)))
    distinct: list[int] = []
    for n in range(len(indices)):
        if not close[n, distinct].any():
            distinct.append(n)
    if len(distinct) < bundle.MIN_PHONE_PHOTOS:
        raise ValueError("too few distinct viewpoints")


def _phone_photos(
    ctx: StageContext, capture: bundle.Bundle, frames: Path, told: bundle.Bundle
) -> list[int] | None:
    """`told`: the scan as the phone wrote it, which its photos must match."""
    if ctx.recipe != "photo-mesh" or capture.manifest["version"] != 1:
        ctx.log("normalize: video (not a v1 photo-mesh scan)")
        return None
    # The worker says so in the stage's parameters: this may run on a machine that does not
    # have the worker's environment.
    allowed = ctx.param("phone_photos", None)
    if not (os.getenv("HEX_PHONE_PHOTOS") == "1" if allowed is None else allowed):
        ctx.log("normalize: video (phone photos disabled)")
        return None
    try:
        live = ctx.input("upload") / bundle.LIVE_DIR
        paths = sorted(live.glob("*.hexphoto"))
        if not bundle.usable_photo_count(len(paths)):
            raise ValueError(f"{len(paths)} photos outside admission range")
        # No optional bytes can leak into video fallback, even on the last bad JPEG.
        with tempfile.TemporaryDirectory(dir=frames.parent, ignore_cleanup_errors=True) as tmp:
            staging = Path(tmp)
            seen: set[int] = set()
            digests: set[str] = set()
            for path in paths:
                index, digest, jpeg = bundle.phone_photo(path, told)
                if index in seen or digest in digests:
                    raise ValueError("duplicate phone photo or frame index")
                seen.add(index)
                digests.add(digest)
                (staging / str(index)).write_bytes(jpeg)
            indices = sorted(seen)
            selected = select_frames(
                [capture.frames[i] for i in indices],
                int(ctx.param("max_frames", bundle.MAX_PHONE_PHOTOS)),
                focus=focus_of(ctx.param("focus")),
                reach_m=float(ctx.param("focus_reach_m", FOCUS_REACH_M)),
            )
            indices = [indices[i] for i in selected]
            if len(indices) < bundle.MIN_PHONE_PHOTOS:
                raise ValueError("too few photos after focus and frame limits")
            _coverage(capture, indices)
            ready = staging / "ready"
            ready.mkdir()
            for n, index in enumerate(indices):
                (staging / str(index)).rename(ready / bundle.frame_name(n, ".jpg"))
            ready.replace(frames)
    except Exception as exc:
        ctx.log(f"normalize: video fallback ({type(exc).__name__}: {exc})")
        return None
    ctx.log(f"normalize: {len(indices)} phone photos with tracked RGB-D coverage")
    return indices


#: The frames a path is measured on: the same for every step that corrects this scan's path,
#: so that they all get the same one.
PATH_FRAMES, PATH_MOVE_M, PATH_TURN_DEG = 350, 0.05, 5.0
#: The whole frame log on the corrected path, beside the unpacked bundle.
TRUE_LOG = "true-path.json"


def correct_path(capture: bundle.Bundle) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The scan's frame log with the phone's path put right (`true_path.py`), and the report.

    A changed row keeps the phone's own pose as `phoneTransform`. Whatever goes wrong here
    leaves the phone's path: a scan was built from that before this step existed."""
    rows = capture.frames
    try:
        chosen = select_frames(
            rows, PATH_FRAMES, min_move_m=PATH_MOVE_M, min_turn_deg=PATH_TURN_DEG
        )
        kept, names = [rows[i] for i in chosen], [str(i) for i in chosen]
        lidar = fill_depth.kept_lidar(capture.directory, kept, names)
        changes, report = true_path.find(kept, lidar, names)
        if not changes:
            return rows, report
        moved = true_path.carry(rows, changes)
        for row, old in zip(moved, rows, strict=True):
            row["phoneTransform"] = old["transform"]
        return moved, report
    except Exception as error:
        return rows, {"corrected": False, "reason": f"{type(error).__name__}: {error}"[:300]}


def true_log(directory: Path) -> list[dict[str, Any]]:
    """Every recorded frame of an unpacked bundle, on the path `normalize` used."""
    saved = directory / TRUE_LOG
    if saved.is_file():
        return list(json.loads(saved.read_text()))
    return bundle.read_bundle(directory).frames


def normalize(ctx: StageContext) -> StageOutcome:
    archive, segments = bundle.bundle_input(ctx.input("upload"))
    directory = ctx.work_dir / "capture-bundle"
    if directory.exists():
        shutil.rmtree(directory)
    capture = bundle.unpack(archive, directory, segments)
    if not capture.manifest.get("video"):
        raise ValueError("this capture has no video stream")
    frames = ctx.output("frames")
    measured: dict[str, Any] = {}
    told = capture
    if bool(ctx.param("true_path", False)):
        # Before any photo is chosen: a focus area is told on the corrected path too.
        rows, report = correct_path(capture)
        ctx.log("true path: " + json.dumps(report))
        measured["truePath"] = json.dumps(report)
        if report["corrected"]:
            capture = replace(capture, frames=rows)
            (directory / TRUE_LOG).write_text(json.dumps(rows))
    chosen = _phone_photos(ctx, capture, frames, told)
    photos = chosen is not None
    if chosen is None:
        chosen, suffix = _video(ctx, capture, frames)
    else:
        suffix = ".jpg"
    images = sorted(frames.glob(f"*{suffix}"))
    log = capture.frames if chosen is None else renumber(capture.frames, chosen)
    if len(images) != len(log):
        raise ValueError("decoded video count differs from the frame log")
    records = []
    for n, (path, record) in enumerate(zip(images, log, strict=True)):
        with Image.open(path) as image:
            if image.size != (record["imageWidth"], record["imageHeight"]):
                raise ValueError("decoded RGB dimensions differ from the frame log")
        records.append(
            frame_meta.FrameRecord(
                name=path.name,
                original=f"photo_{chosen[n]:08d}.jpg" if photos and chosen else "rgb.mov",
                original_size=(record["imageWidth"], record["imageHeight"]),
                frame_size=(record["imageWidth"], record["imageHeight"]),
            ).to_dict()
        )
    platform = {
        "value": "phone-photo" if photos else "phone-video",
        "source": "capture-bundle",
        "evidence": "ARKit",
        "platformEvidence": "claimed",
    }
    source = {
        "format": "hex-capture-v1",
        "frames": len(images),
        "device": capture.manifest["device"],
        "capturedAt": capture.manifest["startedAt"],
        "platform": platform,
        "location": capture.location,
        "selection": "all" if chosen is None else f"{len(log)}/{len(capture.frames)}",
        "sensor": "ARKit LiDAR",
    }
    ctx.output("source_meta.json").write_text(json.dumps(source) + "\n")
    extra: dict[str, Any] = {}
    if ctx.recipe == "photo-mesh":
        try:
            import photo_poses

            extra["photoTrack"] = photo_poses.track(
                told.frames, chosen[0] if chosen else 0, source["capturedAt"]
            )
        except Exception as error:
            ctx.log(f"no photo trajectory: {error}")
    ctx.output("frames_meta.json").write_text(
        json.dumps(
            {
                "schema": "frames_meta/1",
                "format": "hex-capture-v1",
                "platform": platform,
                "frames": records,
                "arkit": log,
                **extra,
                "locations": capture.locations,
            }
        )
        + "\n"
    )
    if photos:
        return StageOutcome(
            metrics={"frames": len(images), "select": "phone-photos", **measured},
            summary=f"{len(images)} live phone photos",
        )
    if chosen is None:
        return StageOutcome(
            metrics={"frames": len(images), "select": "all", **measured},
            summary="All bundle frames",
        )
    return StageOutcome(
        metrics={"frames": len(images), "of": len(capture.frames), "select": "bounded", **measured},
        summary=f"{len(images)} of {len(capture.frames)} bundle frames",
    )


def live_frames(ctx: StageContext) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The photos a scan has sent so far, as `normalize` leaves an archive's: the kept
    frames and every frame with LiDAR, whose planes are in `work_dir/capture-bundle`."""
    live = ctx.input("upload") / bundle.LIVE_DIR
    directory = ctx.work_dir / "capture-bundle"
    if directory.exists():
        shutil.rmtree(directory)
    sent = bundle.live_photos(
        sorted(live.glob("*.hexphoto")), sorted(live.glob("*.hexseg")), directory
    )
    chosen = select_frames(sent.photos, int(ctx.param("max_frames", bundle.MAX_PHONE_PHOTOS)))
    if len(chosen) < MIN_TRACKED_FRAMES:
        raise ValueError(f"only {len(chosen)} photos of this scan are usable yet")
    log = renumber(sent.photos, chosen)
    frames = ctx.output("frames")
    records = []
    for row, index in zip(log, chosen, strict=True):
        name = bundle.frame_name(row["index"], ".jpg")
        (frames / name).write_bytes(sent.jpegs[index])
        size = row["imageWidth"], row["imageHeight"]
        original = f"photo_{sent.photos[index]['index']:08d}.jpg"
        records.append(
            frame_meta.FrameRecord(
                name=name, original=original, original_size=size, frame_size=size
            ).to_dict()
        )
    platform = {
        "value": "phone-photo",
        "source": "live",
        "evidence": "ARKit",
        "platformEvidence": "claimed",
    }
    ctx.output("source_meta.json").write_text(
        json.dumps({"format": "hex-capture-v1", "frames": len(log), "platform": platform}) + "\n"
    )
    document = {
        "schema": "frames_meta/1",
        "format": "hex-capture-v1",
        "platform": platform,
        "frames": records,
        "arkit": log,
        "locations": [],
    }
    ctx.output("frames_meta.json").write_text(json.dumps(document) + "\n")
    # `save_lidar` pairs kept frames with the log by time, so both start at the same zero.
    start = sent.photos[chosen[0]]["timestamp"]
    return log, [{**row, "timestamp": row["timestamp"] - start} for row in sent.log]


def _video(ctx: StageContext, capture: bundle.Bundle, frames: Path) -> tuple[list[int] | None, str]:
    first = capture.frames[0]
    suffix = bundle.frame_suffix(first["imageWidth"], first["imageHeight"])
    # No rotation, resizing, deduplication or quality-based selection. `max_frames` (the
    # mesh recipe's bound) keeps a spread subset of video frames; without it every frame.
    limit = ctx.param("max_frames")
    chosen: list[int] | None = None
    if limit is not None:
        chosen = select_frames(
            capture.frames,
            int(limit),
            min_move_m=float(ctx.param("min_move_m", 0.0)),
            min_turn_deg=float(ctx.param("min_turn_deg", 0.0)),
            focus=focus_of(ctx.param("focus")),
            reach_m=float(ctx.param("focus_reach_m", FOCUS_REACH_M)),
        )
    ctx.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-nostdin",
            "-y",
            "-threads",
            str(int(ctx.param("threads", 2))),
            "-noautorotate",
            "-i",
            str(capture.directory / "rgb.mov"),
            "-map",
            "0:v:0",
            *(["-vf", select_filter(chosen)] if chosen is not None else []),
            "-vsync",
            "0",
            *(["-q:v", str(bundle.JPEG_QUALITY)] if suffix == ".jpg" else []),
            "-start_number",
            "0",
            "-threads",
            str(int(ctx.param("threads", 2))),
            str(frames / f"frame_%08d{suffix}"),
        ]
    )
    return chosen, suffix


#: How far outside a focus sphere a camera may stand and still be kept for it. A phone
#: scan is hand-held from arm's length to a few metres from what it looks at.
FOCUS_REACH_M = 3.0
#: A kept camera outside the sphere looks within this angle of the focus centre.
FOCUS_CONE_DEG = 60.0

Focus = tuple[np.ndarray, float]


def focus_of(value: object) -> Focus | None:
    """`{"center": [x, y, z], "radiusM": r}` in the capture (ARKit) frame, or None."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("focus must be an object with center and radiusM")
    try:
        center = np.asarray(value.get("center"), dtype=np.float64)
        radius = float(value.get("radiusM", 0))
    except (TypeError, ValueError) as error:
        raise ValueError("focus needs a numeric center and radiusM") from error
    if center.shape != (3,) or not np.isfinite(center).all() or not 0 < radius <= 50:
        raise ValueError("focus needs a finite center [x, y, z] and 0 < radiusM <= 50")
    return center, radius


def select_frames(
    frames: list[dict[str, Any]],
    limit: int,
    *,
    min_move_m: float = 0.0,
    min_turn_deg: float = 0.0,
    focus: Focus | None = None,
    reach_m: float = FOCUS_REACH_M,
) -> list[int]:
    """Indices of at most `limit` normally tracked frames, spread over the scan.

    In order: frames that see the focus (when given); then a motion gate that skips a
    frame until the camera moved `min_move_m` or turned `min_turn_deg` since the last kept
    one (a paused phone adds nothing to a mesh); then an even thinning down to `limit`.
    """
    if limit < MIN_TRACKED_FRAMES:
        raise ValueError(f"max_frames must be at least {MIN_TRACKED_FRAMES}")
    cone = float(np.cos(np.radians(FOCUS_CONE_DEG)))
    candidates: list[tuple[int, np.ndarray, np.ndarray]] = []
    for i, record in enumerate(frames):
        if record.get("trackingState") != "normal":
            continue
        transform = bundle.matrix(record["transform"], 4)
        centre = transform[:3, 3]
        # ARKit cameras look down their own -Z.
        forward = -transform[:3, 2] / max(float(np.linalg.norm(transform[:3, 2])), 1e-12)
        if focus is not None:
            offset = focus[0] - centre
            distance = float(np.linalg.norm(offset))
            if distance > focus[1] + reach_m:
                continue
            if distance > focus[1] and float(offset @ forward) < cone * distance:
                continue
        candidates.append((i, centre, forward))
    if focus is not None and len(candidates) < MIN_TRACKED_FRAMES:
        raise ValueError("too few frames see the focus area")
    gated = min_move_m > 0 or min_turn_deg > 0
    turn = float(np.cos(np.radians(min_turn_deg)))
    kept: list[tuple[int, np.ndarray, np.ndarray]] = []
    for candidate in candidates:
        if kept and gated:
            _, centre, forward = kept[-1]
            moved = float(np.linalg.norm(candidate[1] - centre)) >= min_move_m > 0
            turned = float(candidate[2] @ forward) <= turn and min_turn_deg > 0
            if not (moved or turned):
                continue
        kept.append(candidate)
    indices = [i for i, _, _ in kept]
    if len(indices) > limit:
        picks = np.unique(np.round(np.linspace(0, len(indices) - 1, limit)).astype(int))
        indices = [indices[int(p)] for p in picks]
    return indices


def select_filter(indices: list[int]) -> str:
    """An ffmpeg `select` keeping exactly these decoded frame numbers, in order."""
    if not indices:
        raise ValueError("no frames selected")
    return "select=" + "+".join(f"eq(n\\,{i})" for i in indices)


def renumber(frames: list[dict[str, Any]], indices: list[int]) -> list[dict[str, Any]]:
    """The kept records as a frame log of their own: indices and time from zero."""
    start = frames[indices[0]]["timestamp"]
    return [
        {**frames[i], "index": n, "timestamp": frames[i]["timestamp"] - start}
        for n, i in enumerate(indices)
    ]


def seed_model(
    database: Path, frames: list[dict[str, Any]], output: Path, suffix: str = ".png"
) -> None:
    """Keep COLMAP's assigned image IDs; give every frame its measured calibration."""
    output.mkdir(parents=True, exist_ok=True)
    cameras, images = [], []
    with sqlite3.connect(database) as db:
        rows = db.execute("SELECT image_id, name FROM images ORDER BY name").fetchall()
        if [row[1] for row in rows] != [bundle.frame_name(f["index"], suffix) for f in frames]:
            raise ValueError("COLMAP database images do not match the frame log")
        for (image_id, name), frame in zip(rows, frames, strict=True):
            camera_id = image_id
            k = bundle.matrix(frame["intrinsics"], 3)
            params = np.asarray([k[0, 0], k[1, 1], k[0, 2], k[1, 2]], dtype="<f8")
            w, h = frame["imageWidth"], frame["imageHeight"]
            db.execute(
                "INSERT OR REPLACE INTO cameras "
                "(camera_id, model, width, height, params, prior_focal_length) "
                "VALUES (?,1,?,?,?,1)",
                (camera_id, w, h, params.tobytes()),
            )
            db.execute("UPDATE images SET camera_id=? WHERE image_id=?", (camera_id, image_id))
            rotation, translation = bundle.world_to_camera(bundle.matrix(frame["transform"], 4))
            pose = np.concatenate([bundle.quaternion(rotation), translation])
            cameras.append(f"{camera_id} PINHOLE {w} {h} " + " ".join(map(str, params)))
            images.append(f"{image_id} " + " ".join(map(str, pose)) + f" {camera_id} {name}\n")
    (output / "cameras.txt").write_text("\n".join(cameras) + "\n")
    (output / "images.txt").write_text("\n".join(images) + "\n")
    (output / "points3D.txt").write_text("")


def tracked_model(frames: list[dict[str, Any]], output: Path, suffix: str) -> None:
    """The phone's own cameras as a COLMAP model without points: no features, no matching."""
    output.mkdir(parents=True, exist_ok=True)
    cameras, images = [struct.pack("<Q", len(frames))], [struct.pack("<Q", len(frames))]
    for n, frame in enumerate(frames, 1):
        k = bundle.matrix(frame["intrinsics"], 3)
        rotation, translation = bundle.world_to_camera(bundle.matrix(frame["transform"], 4))
        size = frame["imageWidth"], frame["imageHeight"]
        lens = k[0, 0], k[1, 1], k[0, 2], k[1, 2]
        cameras.append(struct.pack("<IiQQ4d", n, 1, *size, *lens))
        pose = *bundle.quaternion(rotation), *translation
        name = bundle.frame_name(frame["index"], suffix).encode()
        images.append(struct.pack("<I7dI", n, *pose, n) + name + b"\0" + struct.pack("<Q", 0))
    (output / "cameras.bin").write_bytes(b"".join(cameras))
    (output / "images.bin").write_bytes(b"".join(images))
    (output / "points3D.bin").write_bytes(struct.pack("<Q", 0))


def phone_cameras(frames_meta: Path, output: Path) -> None:
    """`tracked_model` of a capture's normally tracked photos, before anything is solved."""
    metadata = json.loads(frames_meta.read_text())
    tracked = [r for r in metadata.get("arkit") or [] if r["trackingState"] == "normal"]
    if len(tracked) < MIN_TRACKED_FRAMES:
        raise ValueError(f"{len(tracked)} photos with normal tracking are too few")
    tracked_model(tracked, output, Path(metadata["frames"][0]["name"]).suffix)


def _solve(
    ctx: StageContext,
    tracked: list[dict[str, Any]],
    out: Path,
    suffix: str,
    photos: photo_cameras.Attempt | None = None,
) -> tuple[sfm.Model, dict[str, Any]]:
    """Points matched between the photos, then the cameras refined with them."""
    threads = int(ctx.param("threads", 4))
    image_list = ctx.work_dir / "arkit-images.txt"
    image_list.write_text("".join(bundle.frame_name(r["index"], suffix) + "\n" for r in tracked))
    frames = ctx.input("frames")
    database = ctx.work_dir / "arkit.db"
    database.unlink(missing_ok=True)
    seed = ctx.work_dir / "arkit-seed"
    argv = sfm.feature_extractor_argv(
        database,
        frames,
        camera_model="PINHOLE",
        single_camera=False,
        max_features=int(ctx.param("max_features", 4096)),
        max_image_size=int(ctx.param("max_image_size", 1600)),
        first_octave=0,
        num_threads=threads,
    )
    argv += ["--image_list_path", str(image_list)]
    ctx.run(argv)
    seed_model(database, tracked, seed, suffix)
    # Known metric poses remove the need for incremental/backbone pose estimation.
    # Only normal-tracking images entered the database, so matching cannot include others.
    use_track = ctx.param("pairs") == "tracked"
    if use_track:
        if photos is not None:
            photos.start(database, out, match=True)
        listed = ctx.work_dir / "arkit-pairs.txt"
        names = [bundle.frame_name(r["index"], suffix) for r in tracked]
        pairs = tracked_pairs.tracked_pairs(tracked)
        listed.write_text("".join(f"{names[i]} {names[j]}\n" for i, j in pairs))
        ctx.log(f"matching {len(pairs)} pairs chosen from the phone's cameras")
        ctx.run(sfm.pairs_argv(database, listed, num_threads=threads))
        try:
            model, refinement = _refined(ctx, tracked, out, suffix, database, seed)
        except (ValueError, RuntimeError, subprocess.CalledProcessError) as error:
            refinement = {"status": "fallback", "fallbackReason": str(error)}
        if refinement["status"] in ("accepted", "disabled"):
            return model, refinement
        # The database keeps the pairs it has: this adds the ones only a look at the
        # photos can find, for a scan whose tracking was too far off to choose by.
        ctx.log(f"matching again without the phone's cameras: {refinement['fallbackReason']}")
        shutil.rmtree(out)
        out.mkdir()
    ctx.run(
        sfm.matcher_argv(
            database,
            matcher="sequential",
            overlap=10,
            num_threads=threads,
            vocab_tree=sfm.vocab_tree_path(),
        )
    )
    if photos is not None and not use_track:
        photos.start(database, out)
    told = [{**r, "transform": r.get("phoneTransform", r["transform"])} for r in tracked]
    if told == tracked or not ctx.has_input(fill_depth.LIDAR):
        return _refined(ctx, tracked, out, suffix, database, seed)
    return _photos_say(ctx, tracked, told, out, suffix, database)


#: Once both are refined, the corrected path may have this share of the phone path's matched
#: observations, this many times its pixel error, and be this much further (share of depth)
#: from the LiDAR, before it is dropped. Measured: 0.96 of them, at 0.98 of the error.
FEWER, BLURRIER, FURTHER = 0.85, 1.1, 0.01
# A phone path this far off the LiDAR has the size of the room wrong. Beside it, a path this
# near is kept with fewer matches: a family room turned on the spot had 0.54 and 0.59 of them.
WRONG, RIGHT, FEWEST = 0.15, 0.05, 0.4


def _photos_say(
    ctx: StageContext,
    tracked: list[dict[str, Any]],
    told: list[dict[str, Any]],
    out: Path,
    suffix: str,
    database: Path,
) -> tuple[sfm.Model, dict[str, Any]]:
    """The cameras refined from whichever path the photos, which had no part in it, bear out.

    A big moving thing can bend the LiDAR's path. The room's own points then come out at a
    depth the LiDAR denies, or are matched in fewer photos. Both paths are refined first: a
    path right to a few centimetres has fewer matches than the phone's smooth one until then
    (0.74 of them on two scans whose phone path was 18% and 7% off in depth).

    The corrected path gets one more try with the phone's headings held when `_worth_holding`.
    Refining it freely is not repeatable: of two runs that differed only in the random seed
    one was refused, and that room was built 22% too small on the phone's path. Held, eight
    runs out of eight were accepted, within half a point of each other."""
    with np.load(ctx.input(fill_depth.LIDAR)) as file:
        lidar = {key: file[key] for key in file.files if not key.startswith("~")}

    def solve(
        name: str, rows: list[dict[str, Any]], held: bool = False
    ) -> tuple[sfm.Model, dict[str, Any]]:
        work = ctx.work_dir / f"path-{name}"
        shutil.rmtree(work, ignore_errors=True)
        (work / "poses").mkdir(parents=True)
        # Its own copy: two programs on one database can lock each other out.
        own = work / "arkit.db"
        shutil.copy2(database, own)
        seed_model(own, rows, work / "seed", suffix)
        return _refined(
            ctx, rows, work / "poses", suffix, own, work / "seed", work / "refine", held=held
        )

    solved: dict[str, tuple[sfm.Model, dict[str, Any]]] = {}
    said: dict[str, Any] = {}

    def judge(name: str, running: Future[tuple[sfm.Model, dict[str, Any]]]) -> None:
        try:
            model, report = running.result()
            said[name] = {
                "status": report["status"],
                "error": round(model.mean_reprojection_error, 4),
                **_against_lidar(ctx.work_dir / f"path-{name}" / "poses", lidar),
            }
            if report["status"] == "fallback":
                said[name]["reason"] = report.get("fallbackReason")
            solved[name] = model, report
        except (ValueError, RuntimeError, subprocess.CalledProcessError) as error:
            said[name] = {"status": "failed", "reason": str(error)}

    with ThreadPoolExecutor(2) as pool:
        running = {
            name: pool.submit(solve, name, rows)
            for name, rows in (("true", tracked), ("phone", told))
        }
        for name, future in running.items():
            judge(name, future)
        true, phone = said["true"], said["phone"]
        chosen = "true" if _borne_out(true, phone) else "phone"
        if _worth_holding(true, phone):
            judge("held", pool.submit(solve, "held", tracked, True))
            if _borne_out(said["held"], phone) and (
                chosen == "phone" or _nearer(said["held"], true)
            ):
                chosen = "held"
    if not solved:
        running["phone"].result()
    said["corrected"] = chosen != "phone"
    ctx.log("true path against the photos: " + json.dumps(said))
    if not said["corrected"]:
        tracked[:] = told
    shutil.copytree(ctx.work_dir / f"path-{chosen}" / "poses", out, dirs_exist_ok=True)
    model, report = solved[chosen]
    return model, {**report, "truePath": said}


def _borne_out(true: dict[str, Any], phone: dict[str, Any]) -> bool:
    """Whether the refined cameras on the corrected path hold up beside the phone's own."""
    if phone["status"] == "failed":
        return bool(true["status"] != "failed")
    if true["status"] not in ("accepted", "disabled"):
        return False
    sized = true["off"] is not None and true["off"] <= RIGHT and _far_off(phone)
    return bool(
        true["observations"] >= (FEWEST if sized else FEWER) * phone["observations"]
        and true["error"] <= BLURRIER * phone["error"]
        and (true["off"] is None or phone["off"] is None or true["off"] <= phone["off"] + FURTHER)
    )


def _worth_holding(true: dict[str, Any], phone: dict[str, Any]) -> bool:
    """Whether the corrected path may do better with the phone's headings held: refining it
    was refused, or it lost to a phone path of the wrong size, or it won but is off itself."""
    if true["status"] != "accepted":
        return bool(true["status"] == "fallback")
    if _borne_out(true, phone):
        return true["off"] is not None and true["off"] > RIGHT
    return _far_off(phone)


def _nearer(held: dict[str, Any], true: dict[str, Any]) -> bool:
    return None not in (held["off"], true["off"]) and held["off"] + FURTHER <= true["off"]


def _far_off(path: dict[str, Any]) -> bool:
    return path.get("off") is not None and path["off"] >= WRONG


def _against_lidar(poses: Path, lidar: true_scale.Lidar) -> dict[str, Any]:
    """The matched observations of a model, and how far off the LiDAR its photos' depth is."""
    model = sfm.read_model(poses)
    points = sfm.read_points3d(poses / "points3D.bin")
    rows, _, whose = true_scale.observed(
        points, list(model.images), {c.id: c for c in model.cameras}, lidar
    )
    ratio = np.log(rows[:, 1] / rows[:, 0]) if len(rows) else np.zeros(0)
    photos = [
        abs(float(np.median(ratio[whose == n])))
        for n in np.unique(whose)
        if np.count_nonzero(whose == n) >= 20
    ]
    return {
        "observations": len(points.track),
        "off": round(float(np.median(photos)), 4) if photos else None,
    }


def _refined(
    ctx: StageContext,
    tracked: list[dict[str, Any]],
    out: Path,
    suffix: str,
    database: Path,
    seed: Path,
    work: Path | None = None,
    *,
    held: bool = False,
) -> tuple[sfm.Model, dict[str, Any]]:
    """The matched photos' points and, when they hold up, the cameras refined with them."""
    threads = int(ctx.param("threads", 4))
    frames = ctx.input("frames")
    argv = sfm.point_triangulator_argv(database, frames, seed, out, threads)
    argv += ["--Mapper.fix_existing_images", "1"]
    ctx.run(argv)
    model = sfm.read_model(out)
    if model.registered != len(tracked) or model.points3d == 0:
        raise ValueError("ARKit triangulation did not retain every pose with usable points")
    # Always check the immutable fixed baseline before attempting free-pose BA.
    arkit_refine.verify(model, tracked, None, suffix=suffix)
    refinement = arkit_refine.empty_report("disabled")
    if bool(ctx.param("arkit_refine", True)):
        work = work or ctx.work_dir / "arkit-refine"
        if work.exists():
            shutil.rmtree(work)
        work.mkdir()
        candidate, report_path = work / "model", work / "report.json"
        command = [
            colmap4.python(),
            str(Path(arkit_refine.__file__).resolve()),
            "--source",
            str(out),
            "--database",
            str(database),
            "--frames",
            str(frames),
            "--output",
            str(candidate),
            "--report",
            str(report_path),
        ]
        if not bool(ctx.param("arkit_shared_lens", True)):
            command.append("--no-lens")
        if held:
            command.append("--hold-rotations")
        try:
            ctx.run(command)
            refinement = json.loads(report_path.read_text())
            if refinement.get("status") == "accepted":
                refined = sfm.read_model(candidate)
                arkit_refine.verify(refined, tracked, refinement, suffix=suffix)
        except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
            refinement.update(status="fallback", fallbackReason=str(error))
        if refinement["status"] == "accepted":
            # An IO failure during publication fails the stage; never label a partly
            # copied candidate as the fixed fallback.
            for filename in KEEP:
                shutil.copy2(candidate / filename, out / filename)
            model = sfm.read_model(out)
        else:
            arkit_refine.verify(model, tracked, None, suffix=suffix)
    return model, refinement


def pose(ctx: StageContext) -> StageOutcome:
    metadata = json.loads(ctx.input("frames_meta.json").read_text())
    if metadata.get("format") not in ("hex-capture-v1", "hex-capture-v2"):
        raise ValueError("ARKit pose input is not a capture bundle")
    records = metadata["arkit"]
    previous = -1.0
    for i, record in enumerate(records):
        previous = bundle.validate_frame(record, i, previous)
    tracked = [record for record in records if record["trackingState"] == "normal"]
    excluded = dict(Counter(r["trackingState"] for r in records if r["trackingState"] != "normal"))
    minimum = max(2, int(ctx.param("min_tracked_frames", MIN_TRACKED_FRAMES)))
    if len(tracked) < minimum:
        raise ValueError(
            f"capture bundle has {len(tracked)} of {len(records)} frames with normal "
            f"ARKit tracking; at least {minimum} are needed"
        )
    tracking = {
        "total": len(records),
        "normal": len(tracked),
        "excluded": len(records) - len(tracked),
        "excludedByState": excluded,
    }
    # Normalize chose the extension from the frame size; the names it wrote are the truth.
    suffix = Path(metadata["frames"][0]["name"]).suffix if metadata.get("frames") else ".png"
    out = ctx.output("poses")
    solve = bool(ctx.param("solve", True))
    with ExitStack() as stack:
        photos = (
            photo_cameras.Attempt(ctx, stack)
            if solve and ctx.param("photo_cameras", False)
            else None
        )
        if solve:
            model, refinement = _solve(ctx, tracked, out, suffix, photos)
        else:
            # A build while the scan still records: the phone's tracking is good to a few
            # centimetres at once, and solving takes longer than the texture.
            tracked_model(tracked, out, suffix)
            model, refinement = sfm.read_model(out), arkit_refine.empty_report("disabled")
            if model.registered != len(tracked):
                raise ValueError("the tracked cameras did not all reach the model")
        path = refinement.pop("truePath", None)
        if refinement.get("reprojectionBeforePx") is None:
            refinement["reprojectionBeforePx"] = model.mean_reprojection_error
        document: dict[str, Any] = {
            "source": metadata["format"],
            "registered": model.registered,
            "tracking": tracking,
            "refinement": refinement,
            "points3D": model.points3d,
            "cameras": [camera.to_dict() for camera in model.cameras],
            "images": [image.to_dict() for image in model.images],
            "scale": {
                "metric": True,
                "source": "arkit",
                "note": "ARKit metres; device accuracy unverified",
            },
            "upEstimate": {"up": [0, 1, 0], "source": "arkit-gravity"},
        }
        if photos is not None:
            document = photos.choose(out, document)
            refinement = document["refinement"]
        if refinement["status"] != "photos":
            (out / "poses.json").write_text(json.dumps(document) + "\n")
    return StageOutcome(
        metrics={
            "registered": document["registered"],
            "points3D": document["points3D"],
            "excluded": len(records) - len(tracked),
            # The last word on the scan's path: later passes over the scan follow it.
            **({} if path is None else {"truePath": json.dumps(path, sort_keys=True)}),
            "excludedByState": json.dumps(excluded, sort_keys=True),
            "refinement": json.dumps(
                {key: value for key, value in refinement.items() if key != "corrections"},
                sort_keys=True,
            ),
        },
        summary="ARKit metric poses; refinement " + refinement["status"],
    )
