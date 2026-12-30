"""USB recording to the regular v1 capture.hexcap upload queue.

The phone keeps one Clip per file. Send the result of describe() for each to
POST .../drone/match on Wi-Fi. Give bundle() the returned clips, in order.
This reference packer never transcodes, starts a job, or talks to a network.
"""

from __future__ import annotations

import hashlib
import json
import math
import tarfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import av
import numpy as np
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]


@dataclass(frozen=True)
class Picture:
    time_us: int
    camera: tuple[float, ...]  # DroneKit camera to spin, xyz and xyzw
    lens: tuple[float, ...]  # normalized fx fy cx cy at recording resolution


@dataclass(frozen=True)
class Clip:
    path: Path
    leg: int
    log: list[Picture]
    anchors: list[tuple[int, int]]


def digest(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def times(path: Path) -> list[int]:
    pts: list[int] = []
    with av.open(str(path)) as source:
        if len(source.streams.video) != 1:
            raise ValueError("Expected one camera")
        stream = source.streams.video[0]
        stream.codec_context.thread_count = 2
        for frame in source.decode(stream):
            if (
                frame.pts is None
                or frame.time_base is None
                or len(pts) >= 250000
                or frame.is_corrupt
            ):
                raise ValueError("Missing or corrupt frame")
            us = round(frame.pts * frame.time_base * 1_000_000)
            if pts and us <= pts[-1]:
                raise ValueError("Unordered picture times")
            pts.append(us)
    if not pts:
        raise ValueError("Empty recording")
    return pts


def describe(clip: Clip) -> dict[str, Any]:
    pts = times(clip.path)
    return {
        "sha256": digest(clip.path),
        "leg": clip.leg,
        "ptsUs": [p - pts[0] for p in pts],
        "logUs": [p.time_us for p in clip.log],
        "anchors": clip.anchors,
    }


def record(p: Picture, index: int, t: float, w: int, h: int) -> dict[str, Any]:
    fx, fy, cx, cy = p.lens
    if not (
        len(p.camera) == 7
        and all(map(math.isfinite, p.camera))
        and abs(math.hypot(*p.camera[3:]) - 1) <= 0.001
        and 0.1 <= fx <= 10
        and 0.1 <= fy <= 10
        and 0 <= cx <= 1
        and 0 <= cy <= 1
    ):
        raise ValueError("Invalid logged camera")
    matrix = np.eye(4)
    matrix[:3, :3] = Rotation.from_quat(p.camera[3:]).as_matrix()
    matrix[:3, 3] = p.camera[:3]
    return {
        "index": index,
        "timestamp": t,
        "imageWidth": w,
        "imageHeight": h,
        "trackingState": "normal",
        "transform": matrix.flatten().tolist(),
        "intrinsics": [fx * w, 0, cx * w, 0, fy * h, cy * h, 0, 0, 1],
    }


def join(movie: Path, clips: list[Clip], mappings: list[dict[str, Any]]) -> list[Picture]:
    """Append compatible closed GOPs in decode order. The log is in presentation order."""
    poses = []
    end = 0
    header = None
    with av.open(str(movie), "w", format="mov") as output:
        for clip, mapping in zip(clips, mappings, strict=True):
            if digest(clip.path) != mapping["sha256"]:
                raise ValueError("Recording changed")
            indices = mapping["logIndices"]
            previous = -1
            for i in indices:
                if type(i) is not int or not previous < i < len(clip.log):
                    raise ValueError("Invalid picture match")
                poses.append(clip.log[i])
                previous = i
            with av.open(str(clip.path)) as source:
                video = source.streams.video[0]
                codec = video.codec_context
                current = (codec.name, codec.extradata, codec.width, codec.height, video.time_base)
                if header is None:
                    destination = output.add_stream_from_template(video)
                    header = current
                elif current != header:
                    raise ValueError("Incompatible recordings")
                count = 0
                shift = 0
                for packet in source.demux(video):
                    if not packet.size:
                        continue
                    if (
                        packet.dts is None
                        or packet.pts is None
                        or packet.duration is None
                        or packet.duration <= 0
                        or packet.is_corrupt
                    ):
                        raise ValueError("Missing packet time")
                    if not count:
                        if not packet.is_keyframe:
                            raise ValueError("Incomplete recording")
                        shift = end - packet.dts
                    packet.dts += shift
                    packet.pts += shift
                    end = packet.dts + packet.duration
                    packet.stream = destination
                    output.mux(packet)
                    count += 1
                if count != len(indices):
                    raise ValueError("Incomplete match")
    return poses


def bundle(
    path: Path, clips: list[Clip], mappings: list[dict[str, Any]], started: datetime, device: str
) -> None:
    if not clips or started.utcoffset() is None:
        raise ValueError("Missing recording or start time")
    with TemporaryDirectory(dir=path.parent) as work:
        root = Path(work)
        movie = root / "rgb.mov"
        poses = join(movie, clips, mappings)
        pts = times(movie)
        with av.open(str(movie)) as source:
            video = source.streams.video[0]
            w, h = video.codec_context.width, video.codec_context.height
        with (root / "frames.jsonl").open("w") as file:
            for i, (p, t) in enumerate(zip(poses, pts, strict=True)):
                row = record(p, i, (t - pts[0]) / 1_000_000, w, h)
                file.write(json.dumps(row, allow_nan=False) + "\n")
        files = ["rgb.mov", "frames.jsonl"]
        manifest = {
            "format": "hex-capture",
            "version": 1,
            "device": device,
            "video": movie.name,
            "startedAt": started.astimezone(UTC).isoformat(),
            "frameCount": len(pts),
            "depthFrameCount": 0,
            "smoothedDepthFrameCount": 0,
            "frameLog": files[1],
            "files": [{"path": name, "bytes": (root / name).stat().st_size} for name in files],
        }
        (root / "manifest.json").write_text(json.dumps(manifest))
        with tarfile.open(root / "capture.hexcap", "w", format=tarfile.USTAR_FORMAT) as archive:
            for name in ["manifest.json", *files]:
                entry = archive.gettarinfo(str(root / name), arcname=name)
                entry.uid = entry.gid = entry.mtime = 0
                entry.uname = entry.gname = ""
                with (root / name).open("rb") as file:
                    archive.addfile(entry, file)
        (root / "capture.hexcap").replace(path)
