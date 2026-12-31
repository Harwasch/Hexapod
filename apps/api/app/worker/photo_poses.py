"""Bind the surface's cameras to archived frame times, including later photo passes."""

from __future__ import annotations

import gzip
import json
import logging
import math
from bisect import bisect_left
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from uuid import UUID

import numpy as np
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import Job
from app.models.base import utcnow
from app.models.scene import PhotoPose, SceneScan
from app.services import audit
from app.services.photo_poses import source
from app.services.relocalize import matrix
from app.services.scene_history import publisher, visible_elements
from app.worker import photo

log = logging.getLogger(__name__)
FILE = "photo-poses.json.gz"
# LR1, 2026-12-30. Held-out turn error (median/p90 degrees) with 148 anchors
# of 176 frames, raw 1.46/2.57. In 1 s gap bins from 0 to 5 s the errors were
# 0.12/0.36, 0.18/0.58, 0.32/0.74, 0.49/1.01, 0.59/1.11.
MAX_GAP_US = 3_000_000
# Holding one correction gave 0.20/0.51 at 0-0.5 s and 0.34/0.75 at 0.5-1 s.
MAX_HOLD_US = 1_000_000
# Quick surfaces still use the phone path, without a refined solve.
QUICK_GAP_US = 2_000_000


def _validate(row: dict[str, Any]) -> None:
    if row["status"] == "rejected":
        return
    lens = row["lens"]
    p = lens["params"]
    keys = {"fx", "fy", "cx", "cy"}
    if lens["model"] == "OPENCV":
        keys.update(("k1", "k2", "p1", "p2"))
    elif lens["model"] != "PINHOLE":
        raise ValueError("unknown camera")
    if (
        row["status"] != "solved"
        or set(p) != keys
        or not all(map(math.isfinite, (*p.values(), row["delta"][0])))
        or type(lens["width"]) is not int
        or type(lens["height"]) is not int
        or min(p["fx"], p["fy"], lens["width"], lens["height"], row["delta"][0]) <= 0
        or len(row["delta"]) != 8
    ):
        raise ValueError("invalid photo lens or correction")
    for pose in (row["pose"], row["delta"][1:]):
        if (
            len(pose) != 7
            or not all(map(math.isfinite, pose))
            or not math.isclose(math.hypot(*pose[3:]), 1, abs_tol=1e-6)
        ):
            raise ValueError("invalid camera")


def estimate(anchors: list[PhotoPose], us: int, raw: list[float], index: int) -> PhotoPose | None:
    from scipy.spatial.transform import Rotation, Slerp  # type: ignore[import-untyped]

    if not anchors:
        return None
    i = bisect_left(anchors, us, key=lambda a: a.frame_us)
    neighbours = anchors[max(0, i - 1) : i + 1]
    nearest = min(neighbours, key=lambda a: abs(us - a.frame_us))
    gap = neighbours[-1].frame_us - neighbours[0].frame_us
    limit = QUICK_GAP_US if nearest.first else MAX_GAP_US
    if 0 < gap <= limit:
        a, b = neighbours
        u = (us - a.frame_us) / gap
        assert a.delta and b.delta
        x, y = np.array(a.delta), np.array(b.delta)
        turn = Slerp([0, 1], Rotation.from_quat([x[4:], y[4:]]))(u)
        scale, *shift = (1 - u) * x[:4] + u * y[:4]
    else:
        if nearest.first or abs(us - nearest.frame_us) > MAX_HOLD_US:
            return None
        assert nearest.delta
        scale, *shift = nearest.delta[:4]
        turn = Rotation.from_quat(nearest.delta[4:])
    centre = scale * turn.apply(raw[:3]) + shift
    rotation = turn * Rotation.from_quat(raw[3:])
    return PhotoPose(
        job_id=nearest.job_id,
        capture_id=nearest.capture_id,
        first=nearest.first,
        frame_us=us,
        frame_index=index,
        status="estimated",
        pose=[*centre.tolist(), *rotation.as_quat().tolist()],
        lens=nearest.lens,
    )


def _bind(
    rows: dict[int, PhotoPose],
    trajectory: list[list[float]],
    photos: Mapping[int, tuple[str, int | None]],
) -> None:
    anchors = sorted((r for r in rows.values() if r.status == "solved"), key=lambda r: r.frame_us)
    for frame in trajectory:
        us = round(frame[1] * 1e6)
        if us not in photos:
            continue
        row = rows.get(us) or estimate(anchors, us, frame[2:], int(frame[0]))
        if row:
            row.element_id, device = photos[us]
            if device is not None:
                row.device_ms = device
            rows[us] = row


def _photos(
    db: Session, scan: SceneScan, data: dict[str, Any]
) -> dict[int, tuple[str, int | None]]:
    now = utcnow()
    sensor = str(scan.sensor_id)
    current = visible_elements(
        db, scan.scene_id, now, now, include_unregistered=True, layer="photo", class_name="keyframe"
    )
    times = {int(i): round(t * 1e6) for i, t, *_ in data["trajectory"]}
    photos = {}
    live = {}
    for e in current:
        if publisher(e.id) != sensor:
            continue
        key = e.id.split(":")[-1]
        if e.frame_us is not None:
            photos[e.frame_us] = (e.id, e.device_ms)
        elif e.source == "capture" and key.startswith("full") and key[4:].isdigit():
            # Legacy full photos carry the original archive index, never the solve index.
            if int(key[4:]) in times:
                photos[times[int(key[4:])]] = (e.id, e.device_ms)
        elif e.device_ms is not None or key.isdigit():
            ms = e.device_ms if e.device_ms is not None else int(key)
            live[ms] = (e.id, np.array(e.pose))
    if live:
        trajectory = photo.Trajectory.read(data["trajectory"])
        start = photo._started_ms(data)
        try:
            alignment = photo.align_by_time(
                trajectory, start, [(ms, p) for ms, (_, p) in live.items()], matrix(scan.pose)
            )
        except photo.PhotoRefusedError as exc:
            log.warning("No live photo times: %s", exc)
        else:
            assert alignment.offset_s is not None
            for ms in alignment.matched:
                t = (ms - start) / 1000 - alignment.offset_s
                nearest = trajectory.t[np.argmin(abs(trajectory.t - t))]
                us = round(float(nearest) * 1e6)
                # Auto can keep both live and full-resolution photos at this time.
                photos[us] = (photos[us][0] if us in photos else live[ms][0], ms)
    return photos


def cameras(
    db: Session, scan: SceneScan, job_id: UUID, first: bool, data: dict[str, Any]
) -> list[PhotoPose]:
    if data["schema"] != "photo-poses/1" or data["first"] is not first or not data["frames"]:
        raise ValueError("wrong or empty photo pose file")
    times = {round(t * 1e6): int(i) for i, t, *_ in data["trajectory"]}
    rows = {}
    for item in data["frames"]:
        _validate(item)
        us = item["us"]
        if us in rows:
            raise ValueError("duplicate photo time")
        rows[us] = PhotoPose(
            job_id=job_id,
            capture_id=scan.capture_id,
            frame_us=us,
            frame_index=times[us],
            first=first,
            status=item["status"],
            pose=item.get("pose"),
            lens=item.get("lens"),
            delta=item.get("delta"),
        )
    _bind(rows, data["trajectory"], _photos(db, scan, data))
    return list(rows.values())


def replace(db: Session, job_id: UUID, capture_id: UUID, rows: list[PhotoPose]) -> None:
    clear = delete(PhotoPose).where(PhotoPose.job_id == job_id)
    if audit.enabled(db):
        clear = clear.where(PhotoPose.capture_id == capture_id)
    db.execute(clear)
    db.add_all(rows)
    db.flush()


def publish(db: Session, scan: SceneScan, job_id: UUID, first: bool, directory: Path) -> None:
    try:
        with db.begin_nested():
            if audit.enabled(db):
                job = db.get(Job, job_id)
                if not job or job.capture_id != scan.capture_id:
                    return
                current, _ = source(db, job.capture_id, lock=True)
                if current.id != scan.id:
                    return
            # Even a retry of this same job must fall back to raw on a bad file.
            try:
                data = json.loads(gzip.decompress((directory / FILE).read_bytes()))
                rows = cameras(db, scan, job_id, first, data)
            except Exception as error:
                log.warning("Build %s has no usable photo poses: %s", job_id, error)
                rows = []
            assert scan.capture_id
            replace(db, job_id, scan.capture_id, rows)
    except Exception:
        log.warning("Build %s could not store photo poses", job_id, exc_info=True)


def fullres(db: Session, capture_id: UUID, sensor: str, document: dict[str, Any]) -> None:
    """The pass can run after any number of builds. Keep their original time keys."""
    try:
        with db.begin_nested():
            builds: dict[UUID, dict[int, PhotoPose]] = {}
            poses = select(PhotoPose).where(PhotoPose.capture_id == capture_id)
            if audit.enabled(db):
                current, _ = source(db, capture_id, lock=True)
                if str(current.sensor_id) != sensor:
                    return
                poses = poses.join(Job, Job.id == PhotoPose.job_id).where(
                    Job.capture_id == capture_id
                )
            for row in db.scalars(poses):
                builds.setdefault(row.job_id, {})[row.frame_us] = row
            for rows in builds.values():
                photos = {
                    round(k["t"] * 1e6): (f"kf:{sensor}:full{int(k['index']):05d}", None)
                    for k in document["keyframes"]
                }
                _bind(rows, document["trajectory"], photos)
                db.add_all(list(rows.values()))
            db.flush()
    except Exception:
        log.warning("Capture %s could not bind photo times", capture_id, exc_info=True)
