"""The cameras of one published surface, in the scan's ARKit frame."""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any

import numpy as np

import capture_bundle as bundle
import sfm
from fullres_photo import pose7

FILE = "photo-poses.json.gz"

# LR1, 2026-12-30. Held-out turn error (median/p90 degrees) in successive
# 1 s gap bins, starting at 0 s. Uncorrected 1.46/2.57.
# All 176 registered frames: 0.22/1.57, 0.37/1.93, 0.52/1.92.
# At least 20 matches (148): 0.12/0.36, 0.18/0.58, 0.32/0.74, 0.49/1.01, 0.59/1.11.
MIN_MATCHED_POINTS = 20


def track(frames: list[dict[str, Any]], first: int, started: str) -> dict[str, Any]:
    # Same clock and unmodified trajectory as photo.json. The solver's frame log
    # starts at the first *chosen* frame and may already be on the LiDAR path.
    return {
        "startedAt": started,
        "origin": frames[first]["timestamp"],
        "trajectory": [
            [r["index"], r["timestamp"], *pose7(bundle.matrix(r["transform"], 4))]
            for r in frames
            if r["trackingState"] == "normal"
        ],
    }


def document(
    meta: dict[str, Any], solved: dict[str, Any] | None, size: dict[str, Any] | None
) -> dict[str, Any]:
    """None for solved means quick, even if the parallel solve has finished."""
    clock = meta["photoTrack"]
    factor = float(size["factor"]) if size else 1.0
    centre = np.array(size["centre"]) if size else np.zeros(3)
    images = {i["name"]: i for i in solved["images"]} if solved else {}
    lenses = {c["id"]: c for c in solved["cameras"]} if solved else {}
    report = solved["refinement"] if solved else {}
    dropped = (
        set(report.get("dropped", [])) if report.get("status") in ("accepted", "photos") else set()
    )
    rows = []
    for frame, record in zip(meta["frames"], meta["arkit"], strict=True):
        if record["trackingState"] != "normal":
            continue
        name = frame["name"]
        t = round((clock["origin"] + record["timestamp"]) * 1e6)
        if name in dropped or (report.get("status") == "photos" and name not in images):
            rows.append({"us": t, "status": "rejected"})
            continue
        if solved is None:
            pose = bundle.matrix(record["transform"], 4)
            k = bundle.matrix(record["intrinsics"], 3)
            lens = dict(
                model="PINHOLE",
                width=record["imageWidth"],
                height=record["imageHeight"],
                params=dict(fx=k[0, 0], fy=k[1, 1], cx=k[0, 2], cy=k[1, 2]),
            )
        else:
            image = images[name]
            if image.get("points3D", 0) < MIN_MATCHED_POINTS:
                # Leave this time in the raw track for estimation, just like an unchosen frame.
                continue
            pose = bundle.camera_to_world(
                sfm.quat_to_matrix(image["qvec"]), np.array(image["tvec"])
            )
            lens = lenses[image["cameraId"]]
        raw = bundle.matrix(record.get("phoneTransform", record["transform"]), 4)
        delta = pose @ np.linalg.inv(raw)
        pose[:3, 3] = centre + factor * (pose[:3, 3] - centre)
        # Fold the common scale into the shift. Interpolating it is equivalent to
        # interpolating refined @ inv(raw) first, then scaling the predicted centre.
        delta[:3, 3] = centre + factor * (delta[:3, 3] - centre)
        rows.append(
            dict(us=t, status="solved", pose=pose7(pose), lens=lens, delta=[factor, *pose7(delta)])
        )
    return dict(schema="photo-poses/1", first=solved is None, frames=rows, **clock)


def write(out: Path, metadata: Path, poses: Path | None, size: dict[str, Any] | None) -> None:
    solved = json.loads((poses / "poses.json").read_text()) if poses else None
    data = document(json.loads(metadata.read_text()), solved, size)
    encoded = json.dumps(data, allow_nan=False, separators=(",", ":")).encode()
    (out / FILE).write_bytes(gzip.compress(encoded, compresslevel=1, mtime=0))


def recover(
    meta: dict[str, Any],
    poses: Path | None,
    size: dict[str, Any] | None,
    refinement: str | None,
    photo: dict[str, Any] | None,
    archive: Path | None,
) -> dict[str, Any]:
    """Older normalize logs reset the clock. Recover its origin without decoding RGB."""
    solved = None
    if poses is not None:
        if (poses / "poses.json").is_file():
            solved = json.loads((poses / "poses.json").read_text())
        elif (poses / "images.bin").is_file() and (poses / "cameras.bin").is_file():
            solved = {
                "images": [i.to_dict() for i in sfm._read_images(poses / "images.bin")],
                "cameras": [c.to_dict() for c in sfm._read_cameras(poses / "cameras.bin")],
                "refinement": json.loads(refinement or "{}"),
            }
        else:
            raise ValueError(
                "missing poses.json and camera/image binaries, rerun pose on saved frames"
            )
    if "photoTrack" not in meta:
        if photo:
            clock = {k: photo[k] for k in ("startedAt", "trajectory")}
        elif archive:
            frames = [
                json.loads(line) for line in (archive / "frames.jsonl").read_text().splitlines()
            ]
            manifest = json.loads((archive / "manifest.json").read_text())
            clock = track(frames, 0, manifest["startedAt"])
        else:
            raise ValueError(
                "missing original frame times in frames_meta.json and no photo.json, "
                "extract manifest.json and frames.jsonl from the archive (--archive)"
            )
        original = meta["frames"][0]["original"]
        # Whole-scan video selection starts at the first normally tracked frame.
        times = {i: t for i, t, *_ in clock["trajectory"]}
        start = (
            int(Path(original).stem.removeprefix("photo_")) if original != "rgb.mov" else min(times)
        )
        meta["photoTrack"] = {**clock, "origin": times[start]}
    return document(meta, solved, size)
