"""Size and place a browser camera's recording by the track it had while it was live.

A recording is only pixels, so COLMAP solves its cameras up to an unknown size, turn and
position. While it streamed, though, the camera also had a track in the place's own frame
(metres, +Y up): measured by the browser itself where it has WebXR (`seed-poses.json`,
uploaded beside the recording), otherwise estimated live by tools/live/vision and kept
with each keyframe, which the API hands to the pose stage as `track`. The two are the same
walk, so matching them by time gives the similarity that puts the finished model where the
live one was. COLMAP's shape is kept; the live track only sets the seven numbers.

- turn: every matched frame gives one, from the two orientations. The one most others
  agree with wins, then those within `TURN_DEG` of it are averaged. This needs no
  sideways walk, and frames from before a live track restarted are outvoted;
- size: least squares of the live offsets on the solved ones, over well separated pairs;
- position: the median of what is left.

With no usable track the size comes from how high a phone is held (`scale_estimate`, about
20% either way) and the first camera is the origin, as the live track starts. With neither
the run fails: a model of unknown size must not go into a place.
"""

from __future__ import annotations

import dataclasses
import json
import struct
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt

import scale_estimate
import sfm
from capture_bundle import quaternion
from contracts import StageContext, StageOutcome

F64 = npt.NDArray[np.float64]

SEED_FILE = "seed-poses.json"
SEED_FORMAT = "worldops-seed-poses-v1"
#: OpenGL camera axes (y up, looking down -z) to COLMAP's (y down, looking down +z).
FLIP = np.diag([1.0, -1.0, -1.0])
#: Frames matched to the live track, at least.
MIN_MATCHES = 6
#: Live poses further apart than this are not interpolated between.
MAX_GAP_S = 1.5
#: Frames whose turn is this close to the consensus are used, and at least this share is.
TURN_DEG = 20.0
MIN_AGREE = 0.4
#: The live camera must have moved this far for its offsets to carry a size.
MIN_SPAN_M = 0.3
#: The typical distance left between the two tracks, as a share of the walk's extent.
MAX_RESIDUAL = 0.25


class UnsizedError(ValueError):
    """Nothing says how big this recording is."""


@dataclass(frozen=True)
class Row:
    """One live camera: seconds into the recording, camera to place in OpenGL axes."""

    t: float
    rotation: F64
    centre: F64


def rows_of(values: object) -> list[Row]:
    """`[{t, c2w: 16 row-major}]`, from the seed file or the API. Bad rows are dropped."""
    out: list[Row] = []
    for value in values if isinstance(values, list) else []:
        try:
            t = float(value["t"])
            c2w = np.asarray(value["c2w"], dtype=np.float64).reshape(4, 4)
        except (KeyError, TypeError, ValueError):
            continue
        rotation = c2w[:3, :3]
        if (
            not np.isfinite(t)
            or not np.isfinite(c2w).all()
            or not np.allclose(rotation @ rotation.T, np.eye(3), atol=1e-2)
            or np.linalg.det(rotation) < 0
        ):
            continue
        out.append(Row(t, rotation, c2w[:3, 3]))
    return sorted(out, key=lambda row: row.t)


def seeds(upload: Path) -> list[dict[str, Any]]:
    path = upload / SEED_FILE
    if not path.is_file():
        return []
    document = json.loads(path.read_text())
    if document.get("format") != SEED_FORMAT or document.get("axes") != "opengl":
        raise ValueError(f"{SEED_FILE} is not {SEED_FORMAT} in OpenGL axes")
    rows = document.get("rows")
    return rows if isinstance(rows, list) else []


def at(rows: Sequence[Row], times: Sequence[float], t: float) -> Row | None:
    """The live camera at `t`, between the two poses around it."""
    i = int(np.searchsorted(times, t))
    if i < len(rows) and times[i] == t:
        return rows[i]
    if i == 0 or i == len(rows) or rows[i].t - rows[i - 1].t > MAX_GAP_S:
        return None
    a, b = rows[i - 1], rows[i]
    u = (t - a.t) / (b.t - a.t)
    # Neighbours are a few degrees apart, where the projected mean is the slerp.
    return Row(
        t, _nearest((1 - u) * a.rotation + u * b.rotation), (1 - u) * a.centre + u * b.centre
    )


def _nearest(matrix: F64) -> F64:
    u, _, vt = np.linalg.svd(matrix)
    return np.asarray(u @ np.diag([1.0, 1.0, np.linalg.det(u @ vt)]) @ vt, dtype=np.float64)


def fit(
    model: sfm.Model, times: dict[str, float], rows: Sequence[Row]
) -> tuple[sfm.Similarity, dict[str, object]] | None:
    """The similarity from COLMAP's frame to the live track's, or None if they disagree."""
    stamps = [row.t for row in rows]
    matched = [
        (image, live)
        for image in model.images
        if image.name in times and (live := at(rows, stamps, times[image.name])) is not None
    ]
    if len(matched) < MIN_MATCHES:
        return None
    turns = np.stack([live.rotation @ (image.rotation.T @ FLIP).T for image, live in matched])
    cosine = (np.einsum("aij,bij->ab", turns, turns) - 1) / 2
    angles = np.degrees(np.arccos(np.clip(cosine, -1, 1)))
    near = angles < TURN_DEG
    centre = max(range(len(matched)), key=lambda i: (int(near[i].sum()), -float(angles[i].sum())))
    keep = near[centre]
    if keep.sum() < max(MIN_MATCHES, MIN_AGREE * len(matched)):
        return None
    rotation = _nearest(turns[keep].sum(axis=0))
    solved = np.stack([image.centre for image, _ in matched])[keep] @ rotation.T
    live_centres = np.stack([live.centre for _, live in matched])[keep]
    a, b = np.triu_indices(len(solved), 1)
    offsets, truth = solved[a] - solved[b], live_centres[a] - live_centres[b]
    length = np.linalg.norm(offsets, axis=1)
    far = length >= np.median(length)
    extent = float(np.percentile(np.linalg.norm(truth, axis=1), 95))
    weight = float((offsets[far] ** 2).sum())
    if extent < MIN_SPAN_M or weight <= 0:
        return None
    scale = float((offsets[far] * truth[far]).sum()) / weight
    if not np.isfinite(scale) or scale <= 0:
        return None
    translation = np.median(live_centres - scale * solved, axis=0)
    left = np.linalg.norm(scale * solved + translation - live_centres, axis=1)
    residual = float(np.median(left))
    if residual > MAX_RESIDUAL * extent:
        return None
    return sfm.Similarity(scale, rotation, translation), {
        "matched": len(matched),
        "used": int(keep.sum()),
        "residualM": round(residual, 4),
        "extentM": round(extent, 3),
    }


def by_height(directory: Path, model: sfm.Model) -> tuple[sfm.Similarity, dict[str, object]] | None:
    up = sfm.camera_up(model)
    if up is None:
        return None
    level = sfm.rotation_onto_z(up.up)
    guess = scale_estimate.estimate_metres_per_unit(
        model.centres() @ level.T, sfm.read_points(directory) @ level.T
    )
    if guess is None:
        return None
    # +Z up to +Y up.
    rotation = np.array([[1.0, 0, 0], [0, 0, 1.0], [0, -1.0, 0]]) @ level
    first = min(model.images, key=lambda image: image.name).centre
    return sfm.Similarity(guess.scale, rotation, -guess.scale * rotation @ first), guess.to_dict()


def move(directory: Path, to: sfm.Similarity) -> None:
    """Rewrite a COLMAP model's cameras and points through a similarity, in place."""
    source = directory / "images.bin"
    target = directory / "images.bin.moved"
    with source.open("rb") as read, target.open("wb") as write:
        count = read.read(8)
        write.write(count)
        for _ in range(struct.unpack("<Q", count)[0]):
            image_id, *pose, camera_id = struct.unpack("<IdddddddI", read.read(64))
            rotation = sfm.quat_to_matrix(pose[:4]) @ to.rotation.T
            shift = to.scale * np.asarray(pose[4:]) - rotation @ to.translation
            write.write(
                struct.pack("<IdddddddI", image_id, *quaternion(rotation), *shift, camera_id)
            )
            while (byte := read.read(1)) != b"\0":
                if not byte:
                    raise ValueError("images.bin ends inside a name")
                write.write(byte)
            write.write(b"\0")
            observations = read.read(8)
            write.write(observations)
            left = 24 * struct.unpack("<Q", observations)[0]
            while left:
                block = read.read(min(left, 1 << 20))
                if not block:
                    raise ValueError("images.bin ends inside an image")
                write.write(block)
                left -= len(block)
    target.replace(source)
    points = sfm.read_points3d(directory / "points3D.bin")
    sfm.write_points3d(
        directory / "points3D.bin", dataclasses.replace(points, xyz=to.apply(points.xyz))
    )
    # COLMAP 4's extra files hold the poses again, in the old frame.
    for name in ("rigs.bin", "frames.bin"):
        (directory / name).unlink(missing_ok=True)


def keep_seeds(ctx: StageContext) -> None:
    """After `ffmpeg_frames`: carry the browser's own poses to the pose stage."""
    rows = seeds(ctx.input("upload"))
    if not rows:
        return
    path = ctx.output("frames_meta.json")
    path.write_text(json.dumps({**json.loads(path.read_text()), "seedPoses": rows}) + "\n")


def place(ctx: StageContext, outcome: StageOutcome) -> StageOutcome:
    """After `colmap`: put its model into the place's frame, in metres."""
    out = ctx.output("poses")
    meta = json.loads(ctx.input("frames_meta.json").read_text())
    times = {
        str(frame["name"]): float(frame["offsetS"])
        for frame in meta["frames"]
        if frame.get("offsetS") is not None
    }
    model = sfm.read_model(out)
    found, source, metric = None, "", False
    for name, values, measured in (
        ("webxr", meta.get("seedPoses"), True),
        ("live-estimate", ctx.param("track"), False),
    ):
        rows = rows_of(values)
        found = fit(model, times, rows)
        ctx.log(f"browser track: {name}: {len(rows)} poses, {'used' if found else 'not usable'}")
        if found:
            source, metric = name, measured
            break
    if not found:
        found, source = by_height(out, model), "camera-height"
    if not found:
        raise UnsizedError(
            "nothing says how big this recording is: it matches no live track, and the "
            "ground under the camera was not seen well enough to estimate from"
        )
    similarity, evidence = found
    move(out, similarity)
    moved = sfm.read_model(out)
    summary = out / "poses.json"
    document = json.loads(summary.read_text())
    document |= {
        "images": [image.to_dict() for image in moved.images],
        "scale": {
            "metric": metric,
            "source": source,
            "metresPerUnit": similarity.scale,
            "evidence": evidence,
        },
        "upEstimate": {"up": [0, 1, 0], "source": source},
    }
    summary.write_text(json.dumps(document) + "\n")
    return dataclasses.replace(
        outcome,
        metrics={
            **outcome.metrics,
            "sizeFrom": source,
            "metresPerUnit": round(similarity.scale, 6),
        },
        summary=f"{outcome.summary}; size from {source}",
    )
