"""Hex capture v1 and v2: strict archive parsing and ARKit camera-to-COLMAP conversion.

No archive member is extracted with tarfile.extract: links, paths, duplicates,
undeclared payloads, expanded sizes and malformed frame identities fail closed.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import re
import shutil
import tarfile
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
from PIL import Image

import phone_depth
import video
from errors import ArchiveIncompleteError as ArchiveIncompleteError

F64 = npt.NDArray[np.float64]
NAME = re.compile(r"[A-Za-z0-9_.-]{1,99}\Z")
# Resource bounds, not quality thresholds. No subsampling inside these bounds.
MAX_BYTES = 128 * 1024**3
MAX_MANIFEST = 64 * 1024**2
MAX_FRAMES = 1_000_000
MAX_LINE = 16384
MAX_CAPTURE_INFO = 64 * 1024
MAX_DIAGNOSTIC_NAMES = 10
# Input precision bounds for float32 ARKit poses, not reconstruction quality gates.
# See docs/CAPTURE_BUNDLE.md for the drift envelope and synthetic measurements.
ROTATION_ERROR_MAX = 1e-3
HOMOGENEOUS_ERROR_MAX = 1e-6


@dataclass(frozen=True)
class Bundle:
    directory: Path
    manifest: dict[str, Any]
    frames: list[dict[str, Any]]
    locations: list[dict[str, Any]]
    location: dict[str, object] | None
    stills: tuple[dict[str, Any], ...] = ()


def safe_name(name: object) -> str:
    if not isinstance(name, str) or not NAME.fullmatch(name) or name in (".", ".."):
        raise ValueError("bundle names must be flat ASCII filenames")
    return name


def integer(value: object, label: str, *, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise ValueError(f"{label} must be an integer >= {minimum}")
    return value


def matrix(value: object, size: int) -> F64:
    if not isinstance(value, list) or len(value) != size * size:
        raise ValueError("incorrect matrix dimensions")
    if any(type(v) not in (int, float) for v in value):
        raise ValueError("matrix entries must be numbers")
    result = np.asarray(value, dtype=np.float64).reshape(size, size)
    if not np.isfinite(result).all():
        raise ValueError("nonfinite matrix")
    return result


def world_to_camera(transform: F64) -> tuple[F64, F64]:
    """Invert the nearest proper rotation; keep ARKit's metric Y-up world and centre.

    Raw observations stay in frames_meta; both seeding and fixed-pose checks call this
    conversion so that COLMAP always sees the same corrected, orthonormal rotation.
    """
    if transform.shape != (4, 4) or not np.isfinite(transform).all():
        raise ValueError("camera transform must be a proper rigid transform; error=nonfinite/shape")
    rotation, centre = transform[:3, :3], transform[:3, 3]
    with np.errstate(over="ignore", invalid="ignore"):
        error = float(np.max(np.abs(rotation.T @ rotation - np.eye(3))))
        determinant = float(np.linalg.det(rotation))
    row_error = float(np.max(np.abs(transform[3] - [0, 0, 0, 1])))
    if (
        not math.isfinite(error)
        or not math.isfinite(determinant)
        or error > ROTATION_ERROR_MAX
        or determinant <= 0
        or row_error > HOMOGENEOUS_ERROR_MAX
    ):
        raise ValueError(
            "camera transform must be a proper rigid transform; "
            f"orthonormality error={error:.9g}, det={determinant:.9g}, "
            f"last-row error={row_error:.9g}"
        )
    u, _, vt = np.linalg.svd(rotation)
    # Polar/SVD projection onto SO(3), explicitly enforcing det +1.
    if np.linalg.det(u @ vt) < 0:
        u[:, -1] *= -1
    corrected = u @ vt
    converted = np.diag([1.0, -1.0, -1.0]) @ corrected.T
    return converted, -converted @ centre


def camera_to_world(rotation: F64, translation: F64) -> F64:
    result = np.eye(4)
    result[:3, :3] = rotation.T @ np.diag([1.0, -1.0, -1.0])
    result[:3, 3] = -rotation.T @ translation
    return result


def quaternion(rotation: F64) -> F64:
    """Hamilton w,x,y,z via the symmetric eigenproblem, stable also at 180 degrees."""
    r = rotation
    k = (
        np.array(
            [
                [
                    r[0, 0] - r[1, 1] - r[2, 2],
                    r[0, 1] + r[1, 0],
                    r[0, 2] + r[2, 0],
                    r[2, 1] - r[1, 2],
                ],
                [
                    r[0, 1] + r[1, 0],
                    r[1, 1] - r[0, 0] - r[2, 2],
                    r[1, 2] + r[2, 1],
                    r[0, 2] - r[2, 0],
                ],
                [
                    r[0, 2] + r[2, 0],
                    r[1, 2] + r[2, 1],
                    r[2, 2] - r[0, 0] - r[1, 1],
                    r[1, 0] - r[0, 1],
                ],
                [r[2, 1] - r[1, 2], r[0, 2] - r[2, 0], r[1, 0] - r[0, 1], np.trace(r)],
            ]
        )
        / 3
    )
    _, vectors = np.linalg.eigh(k)
    q = vectors[:, -1][[3, 0, 1, 2]]
    return q if q[0] >= 0 else -q


def validate_frame(frame: dict[str, Any], index: int, previous: float) -> float:
    if integer(frame.get("index"), "index") != index:
        raise ValueError("frame indices must be consecutive from zero")
    timestamp = frame.get("timestamp")
    if (
        not isinstance(timestamp, int | float)
        or isinstance(timestamp, bool)
        or not math.isfinite(timestamp)
        or timestamp <= previous
        or (index == 0 and timestamp != 0)
    ):
        raise ValueError("timestamps must start at zero and strictly increase")
    try:
        transform = matrix(frame.get("transform"), 4)
        if frame.get("trackingState") == "normal":
            world_to_camera(transform)
    except ValueError as error:
        if frame.get("trackingState") != "normal":
            raise ValueError(f"frame {index}: {error}") from error
        detail = str(error).removeprefix("camera transform must be a proper rigid transform; ")
        raise ValueError(
            f"camera transform must be a proper rigid transform; frame {index}; error={detail}"
        ) from error
    k = matrix(frame.get("intrinsics"), 3)
    if (
        k[0, 0] <= 0
        or k[1, 1] <= 0
        or not np.array_equal(k[[0, 1, 2, 2, 2], [1, 0, 0, 1, 2]], [0, 0, 0, 0, 1])
    ):
        raise ValueError("intrinsics must be an unskewed pinhole matrix")
    integer(frame.get("imageWidth"), "imageWidth", minimum=1)
    integer(frame.get("imageHeight"), "imageHeight", minimum=1)
    if not isinstance(frame.get("trackingState"), str):
        raise ValueError("missing tracking state")
    validate_exposure(frame, index)
    return float(timestamp)


def finite_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def validate_exposure(frame: dict[str, Any], index: int) -> None:
    """Optional per-frame camera exposure (app 2026-11+); older bundles omit every field."""
    duration = frame.get("exposureDurationS")
    if duration is not None and not (finite_number(duration) and 0 < duration <= 1):
        raise ValueError(f"frame {index}: exposureDurationS must be in (0, 1] seconds")
    offset = frame.get("exposureOffsetEV")
    if offset is not None and not finite_number(offset):
        raise ValueError(f"frame {index}: exposureOffsetEV must be a finite number")
    iso = frame.get("iso")
    if iso is not None and not (finite_number(iso) and iso > 0):
        raise ValueError(f"frame {index}: iso must be positive")
    gains = frame.get("whiteBalanceGains")
    if gains is not None and not (
        isinstance(gains, list)
        and len(gains) == 3
        and all(finite_number(g) and g > 0 for g in gains)
    ):
        raise ValueError(f"frame {index}: whiteBalanceGains must be three positive numbers")


VIDEO_FORMAT_KINDS = {"default", "4k"}
#: Why the app's 4K probe fell back: no depth within its budget, or depth of another aspect.
FALLBACK_REASONS = {"noDepth", "depthAspect"}
EXPOSURE_MODES = {"auto", "locked", "custom"}
WHITE_BALANCE_MODES = {"auto", "locked"}


def validate_capture_settings(manifest: dict[str, Any], first: dict[str, Any]) -> None:
    """Optional manifest records of the ARKit video format and the exposure lock."""
    video_format = manifest.get("videoFormat")
    if video_format is not None:
        if not isinstance(video_format, dict) or video_format.get("kind") not in VIDEO_FORMAT_KINDS:
            raise ValueError("videoFormat.kind must be one of " + str(sorted(VIDEO_FORMAT_KINDS)))
        size = (
            integer(video_format.get("width"), "videoFormat.width", minimum=1),
            integer(video_format.get("height"), "videoFormat.height", minimum=1),
        )
        integer(video_format.get("framesPerSecond"), "videoFormat.framesPerSecond", minimum=1)
        # ARKit reports the format landscape, as capturedImage is stored.
        if size != (first["imageWidth"], first["imageHeight"]):
            raise ValueError("videoFormat size differs from the recorded frames")
        fallback = video_format.get("fallback")
        if fallback is not None:
            if not isinstance(fallback, dict) or fallback.get("reason") not in FALLBACK_REASONS:
                raise ValueError(
                    "videoFormat.fallback.reason must be " + str(sorted(FALLBACK_REASONS))
                )
            integer(fallback.get("imageWidth"), "videoFormat.fallback.imageWidth", minimum=1)
            integer(fallback.get("imageHeight"), "videoFormat.fallback.imageHeight", minimum=1)
            for key in ("depthWidth", "depthHeight"):
                if fallback.get(key) is not None:
                    integer(fallback[key], f"videoFormat.fallback.{key}", minimum=1)
    control = manifest.get("exposureControl")
    if control is not None:
        if (
            not isinstance(control, dict)
            or control.get("mode") not in EXPOSURE_MODES
            or control.get("whiteBalance") not in WHITE_BALANCE_MODES
        ):
            raise ValueError("exposureControl needs a known mode and whiteBalance")
        for key, upper in (("durationS", 1.0), ("iso", math.inf)):
            value = control.get(key)
            if value is not None and not (finite_number(value) and 0 < value <= upper):
                raise ValueError(f"exposureControl.{key} must be positive")
        shortfall = control.get("shortfallEV")
        if shortfall is not None and not (finite_number(shortfall) and shortfall >= 0):
            raise ValueError("exposureControl.shortfallEV must be a non-negative number")


#: The largest frame the bundle normalizer still extracts losslessly: the 4:3 1920x1440
#: ARKit default. 720 such PNGs are ~4 GB; the same count at 3840x2160 is ~11-13 GB, beyond
#: what the 20 GB capture worker can hold beside the archive. Larger frames are written as
#: JPEG at ffmpeg -q:v 2, the quality the ordinary video path already trains from.
MAX_PNG_PIXELS = 1920 * 1440
JPEG_QUALITY = 2


def frame_suffix(width: int, height: int) -> str:
    """The extension normalize gives a bundle's frames at this size."""
    return ".png" if width * height <= MAX_PNG_PIXELS else ".jpg"


def frame_name(index: int, suffix: str = ".png") -> str:
    return f"frame_{index:08d}{suffix}"


def read_locations(
    directory: Path, manifest: dict[str, Any]
) -> tuple[list[dict[str, Any]], dict[str, object] | None]:
    """Retain all fixes; locate from the first fix with the lowest positive uncertainty."""
    locations: list[dict[str, Any]] = []
    best = None
    if manifest.get("locationLog") is not None:
        if manifest["locationLog"] != "location.jsonl":
            raise ValueError("v1 locationLog must be location.jsonl")
        with (directory / "location.jsonl").open() as log:
            while line := log.readline(MAX_LINE + 1):
                if len(line) > MAX_LINE or len(locations) >= MAX_FRAMES:
                    raise ValueError("location log exceeds limits")
                fix = json.loads(line)
                fields = (
                    "timestamp",
                    "lat",
                    "lon",
                    "altitudeM",
                    "horizontalAccuracyM",
                    "verticalAccuracyM",
                )
                if (
                    not isinstance(fix, dict)
                    or any(
                        type(fix.get(key)) not in (int, float) or not math.isfinite(fix[key])
                        for key in fields
                    )
                    or not (-90 <= fix["lat"] <= 90 and -180 <= fix["lon"] <= 180)
                ):
                    raise ValueError("invalid bundle location fix")
                locations.append(fix)
                if fix["horizontalAccuracyM"] > 0 and (
                    best is None or fix["horizontalAccuracyM"] < best["horizontalAccuracyM"]
                ):
                    best = fix
    if manifest.get("location") != best:
        raise ValueError("manifest location does not match the location log summary")
    location = (
        None
        if best is None
        else video.Location(
            lat=best["lat"],
            lon=best["lon"],
            altitude_m=best["altitudeM"] if best["verticalAccuracyM"] >= 0 else None,
            source="capture-bundle-corelocation",
            accuracy_m=best["horizontalAccuracyM"],
        ).to_dict()
    )
    return locations, location


def validate_live_splat(path: Path) -> None:
    """Bounded validation of the optional preview export; never initializes training."""
    properties = [
        "x",
        "y",
        "z",
        "nx",
        "ny",
        "nz",
        "f_dc_0",
        "f_dc_1",
        "f_dc_2",
        "opacity",
        "scale_0",
        "scale_1",
        "scale_2",
        "rot_0",
        "rot_1",
        "rot_2",
        "rot_3",
    ]
    with path.open("rb") as stream:
        lines = []
        for _ in range(32):
            line = stream.readline(256)
            lines.append(line)
            if line == b"end_header\n":
                break
        header = b"".join(lines).decode("ascii")
        expected = ["ply", "format binary_little_endian 1.0"]
        if header.splitlines()[:2] != expected or lines[-1] != b"end_header\n":
            raise ValueError("invalid live splat header")
        fields = [line for line in header.splitlines()[2:-1] if not line.startswith("comment ")]
        if not fields or not fields[0].startswith("element vertex "):
            raise ValueError("invalid live splat vertex count")
        count = int(fields[0].removeprefix("element vertex "))
        if not 0 <= count <= 32768 or fields[1:] != [
            "property float " + name for name in properties
        ]:
            raise ValueError("invalid live splat properties/count")
        payload = stream.read(32768 * 17 * 4 + 1)
        if (
            len(payload) != count * 17 * 4
            or not np.isfinite(np.frombuffer(payload, dtype="<f4")).all()
        ):
            raise ValueError("invalid live splat payload")


def diagnostic_names(names: set[str]) -> str:
    ordered = sorted(names)
    result = json.dumps(ordered[:MAX_DIAGNOSTIC_NAMES])
    remaining = len(ordered) - MAX_DIAGNOSTIC_NAMES
    return result + (f" (+{remaining} more)" if remaining > 0 else "")


def validate_capture_info(path: Path) -> None:
    """App metadata is optional and opaque to reconstruction, but bounded JSON."""
    with path.open("rb") as stream:
        data = stream.read(MAX_CAPTURE_INFO + 1)
    if len(data) > MAX_CAPTURE_INFO:
        raise ValueError(f"capture-info.json exceeds {MAX_CAPTURE_INFO} byte limit")

    def reject_constant(value: str) -> None:
        raise ValueError(f"invalid JSON constant: {value}")

    try:
        value = json.loads(data.decode("utf-8"), parse_constant=reject_constant)
    except (ValueError, RecursionError) as error:
        raise ValueError("capture-info.json must contain valid UTF-8 JSON") from error
    if not isinstance(value, dict):
        raise ValueError("capture-info.json must contain a JSON object")


def area_originals(directory: Path, inventory: dict[str, int], used: set[str]) -> set[str]:
    """Opaque Apple originals. Logical paths are metadata, never extraction targets."""
    if not 0 < inventory.get("area.json", 0) <= MAX_MANIFEST:
        raise ValueError("missing or oversized area index")
    index = json.loads((directory / "area.json").read_text())
    if not isinstance(index, dict) or integer(index.get("version"), "area version") != 1:
        raise ValueError("unsupported area index")
    members = index.get("members")
    if not isinstance(members, list) or len(members) > MAX_FRAMES:
        raise ValueError("invalid area inventory")
    used.add("area.json")
    paths: set[str] = set()
    originals: set[str] = set()
    for i, member in enumerate(members):
        name = f"area_{i:08d}.bin"
        if (
            not isinstance(member, dict)
            or member.get("file") != name
            or inventory.get(name) != integer(member.get("bytes"), "area bytes")
        ):
            raise ValueError("invalid area member")
        path = member.get("path")
        if (
            not isinstance(path, str)
            or not path.startswith(("images/", "checkpoints/"))
            or any(part in ("", ".", "..") for part in path.split("/"))
            or "\\" in path
            or "\0" in path
            or path in paths
        ):
            raise ValueError("invalid area path")
        paths.add(path)
        used.add(name)
        if path.startswith("images/") and path.lower().endswith(
            (".heic", ".heif", ".jpg", ".jpeg")
        ):
            if not inventory[name]:
                raise ValueError("empty area image")
            originals.add(name)
    return originals


def read_stills(
    directory: Path, inventory: dict[str, int], used: set[str], originals: set[str] | None = None
) -> tuple[dict[str, Any], ...]:
    if inventory["stills.json"] > MAX_MANIFEST:
        raise ValueError("still log too large")
    rows = json.loads((directory / "stills.json").read_text())
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_FRAMES:
        raise ValueError("invalid still count")
    previous = -1.0
    size = None
    for i, row in enumerate(rows):
        name = f"still_{i:08d}.jpg"
        if not isinstance(row, dict) or row.get("file") != name or name not in inventory:
            raise ValueError("invalid still reference")
        used.add(name)
        frame, blur = row.get("frame"), row.get("blurPixels")
        if originals is not None:
            original = safe_name(row.get("original"))
            if original not in originals or blur is not None:
                raise ValueError("invalid area derivative")
            originals.remove(original)
        elif (
            not isinstance(frame, dict)
            or frame.get("exposureDurationS") is None
            or blur is None
            or not finite_number(blur)
            or not 0 <= blur < 2
        ):
            raise ValueError("invalid still metadata")
        if (
            not isinstance(frame, dict)
            or frame.get("trackingState") != "normal"
            or frame.get("depth") is not None
            or frame.get("smoothedDepth") is not None
        ):
            raise ValueError("invalid still metadata")
        # Still timestamps use the depth stream origin, so the first need not be zero.
        timestamp = frame.get("timestamp")
        if (
            timestamp is None
            or not finite_number(timestamp)
            or timestamp < 0
            or timestamp <= previous
        ):
            raise ValueError("invalid still timestamp")
        validate_frame({**frame, "timestamp": 0 if i == 0 else timestamp}, i, previous)
        previous = timestamp
        with Image.open(directory / name, formats=["JPEG"]) as image:
            if (
                image.size != (frame["imageWidth"], frame["imageHeight"])
                or (size and image.size != size)
                or image.width * image.height > 16_000_000
            ):
                raise ValueError("incorrect still dimensions")
            size = image.size
            image.load()
    return tuple(rows)


def read_bundle(directory: Path) -> Bundle:
    manifest_path = directory / "manifest.json"
    if manifest_path.stat().st_size > MAX_MANIFEST:
        raise ValueError("manifest too large")
    manifest = json.loads(manifest_path.read_text())
    if (
        not isinstance(manifest, dict)
        or type(manifest.get("version")) is not int
        or manifest["version"] not in (1, 2)
        or manifest.get("format") != "hex-capture"
    ):
        raise ValueError("unsupported capture bundle version/format")
    model = manifest["version"] == 2
    if model and (
        manifest.get("mode") != "model"
        or manifest.get("stillLog") != "stills.json"
        or manifest.get("video") not in (None, "rgb.mov")
        or manifest.get("frameLog") != "frames.jsonl"
    ):
        raise ValueError("invalid model bundle streams")
    if not model and (
        manifest.get("video") != "rgb.mov"
        or manifest.get("frameLog") != "frames.jsonl"
        or manifest.get("mode", "splat") != "splat"
    ):
        raise ValueError("v1 requires rgb.mov and frames.jsonl")
    if not isinstance(manifest.get("device"), str) or not isinstance(
        manifest.get("startedAt"), str
    ):
        raise ValueError("missing capture provenance")
    started = datetime.fromisoformat(manifest["startedAt"])
    if started.utcoffset() != timedelta(0):
        raise ValueError("startedAt must be an ISO 8601 UTC timestamp")
    count = integer(manifest.get("frameCount"), "frameCount", minimum=1)
    if count > MAX_FRAMES:
        raise ValueError("too many frames")
    entries = manifest.get("files")
    if not isinstance(entries, list):
        raise ValueError("missing file inventory")
    inventory: dict[str, int] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("invalid file entry")
        name = safe_name(entry.get("path"))
        if name in inventory or name == "manifest.json":
            raise ValueError("duplicate or reserved filename")
        size = integer(entry.get("bytes"), "bytes")
        path = directory / name
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"inventoried file missing or not a regular file: {name}")
        actual_size = path.stat().st_size
        if actual_size != size:
            raise ValueError(
                f"file size/inventory mismatch: {name}; actual={actual_size}, inventoried={size}"
            )
        inventory[name] = size
    actual = {p.name for p in directory.iterdir()}
    if sum(inventory.values()) > MAX_BYTES:
        raise ValueError("bundle too large")
    required = {"frames.jsonl"}
    if model:
        required.add("stills.json")
    if manifest.get("video"):
        required.add("rgb.mov")
    if missing_required := required - set(inventory):
        raise ValueError(
            f"referenced files missing from inventory={diagnostic_names(missing_required)}"
        )
    if empty_required := {name for name in required if inventory[name] == 0}:
        raise ValueError(f"required bundle files empty={diagnostic_names(empty_required)}")
    frames: list[dict[str, Any]] = []
    used = required.copy()
    # Optional raw replay data. Never send it to a decoder or reconstruction tool.
    journal = {"session.jsonl", "session.bin"}
    if journal.intersection(inventory):
        if (
            not journal.issubset(inventory)
            or not 0 < inventory["session.jsonl"] <= 32 * 1024**2
            or inventory["session.bin"] > 512 * 1024**2
        ):
            raise ValueError("invalid session journal pair or size")
        used.update(journal)
        if model and inventory.get("shutters.bin", 2**33) < 2**33:
            used.add("shutters.bin")
    area = manifest.get("engine") == "area"
    if area and (not model or manifest.get("video") or not journal.issubset(inventory)):
        raise ValueError("invalid area streams")
    originals = area_originals(directory, inventory, used) if area else None
    stills = read_stills(directory, inventory, used, originals) if model else ()
    if model and "mesh.ply" in inventory:
        used.add("mesh.ply")  # Optional LiDAR snapshot, never fed to external tools.
    # Known optional app metadata, opaque to reconstruction. Existing inventory
    # checks still enforce a regular file, exact size and the total byte bound.
    if "capture-info.json" in inventory:
        validate_capture_info(directory / "capture-info.json")
        used.add("capture-info.json")
    if manifest.get("locationLog") is not None:
        if manifest["locationLog"] != "location.jsonl":
            raise ValueError("v1 locationLog must be location.jsonl")
        used.add("location.jsonl")
    if "liveSplat" in manifest:
        if manifest["liveSplat"] != "livesplat.ply":
            raise ValueError("liveSplat must reference inventoried livesplat.ply")
        used.add("livesplat.ply")
    counts = {"depth": 0, "smoothedDepth": 0}
    previous = -1.0
    with (directory / "frames.jsonl").open() as log:
        while line := log.readline(MAX_LINE + 1):
            if len(line) > MAX_LINE or len(frames) >= MAX_FRAMES:
                raise ValueError("frame log exceeds resource limits")
            frame = json.loads(line)
            if not isinstance(frame, dict):
                raise ValueError("frame must be an object")
            previous = validate_frame(frame, len(frames), previous)
            if frames and (frame["imageWidth"], frame["imageHeight"]) != (
                frames[0]["imageWidth"],
                frames[0]["imageHeight"],
            ):
                raise ValueError("video dimensions changed")
            for key in counts:
                depth = frame.get(key)
                if depth is None:
                    continue
                if not isinstance(depth, dict):
                    raise ValueError("invalid depth reference")
                width = integer(depth.get("width"), "depth width", minimum=1)
                height = integer(depth.get("height"), "depth height", minimum=1)
                for field in ("file", "confidence"):
                    name = safe_name(depth.get(field))
                    if name in used:
                        raise ValueError(f"depth reference reused: {name}")
                    used.add(name)
                    # Accumulate missing names for the aggregate diagnostic below.
                    if name in inventory:
                        phone_depth.plane(
                            directory / name,
                            width,
                            height,
                            confidence=field == "confidence",
                            inventory_size=inventory[name],
                        )
                counts[key] += 1
            frames.append(frame)
    if area and frames != [row["frame"] for row in stills]:
        raise ValueError("inconsistent area observations")
    if frames:
        validate_capture_settings(manifest, frames[0])
    unreferenced = set(inventory) - used
    missing = used - set(inventory)
    if len(frames) != count or unreferenced or missing:
        raise ValueError(
            f"capture bundle mismatch: frames.jsonl line count={len(frames)}; "
            f"manifest frameCount={count}; "
            f"inventory files not referenced={diagnostic_names(unreferenced)}; "
            f"referenced files missing from inventory={diagnostic_names(missing)}"
        )
    if actual != set(inventory) | {"manifest.json"}:
        raise ValueError(
            "undeclared bundle files="
            + diagnostic_names(actual - set(inventory) - {"manifest.json"})
        )
    # Validate optional payload contents only after their references are reconciled.
    locations, location = read_locations(directory, manifest)
    if "liveSplat" in manifest:
        validate_live_splat(directory / "livesplat.ply")
    for key, actual_count in counts.items():
        if integer(manifest.get(key + "FrameCount"), key + "FrameCount") != actual_count:
            raise ValueError("depth count mismatch")
    return Bundle(directory, manifest, frames, locations, location, stills)


#: Where the worker puts live segments beside the archive (apps/api bundle_segments).
LIVE_DIR = "live"
MIN_PHONE_PHOTOS = 120
MAX_PHONE_PHOTOS = 350


def usable_photo_count(count: int) -> bool:
    """Count gate shared by the archive diff, worker and normalize."""
    return MIN_PHONE_PHOTOS <= count <= MAX_PHONE_PHOTOS


def bundle_input(upload: Path) -> tuple[Path, list[Path]]:
    """The one `.hexcap` archive of an upload input, and its live segments, if any.

    Segments are small USTARs of whole members the phone uploaded while it was still
    recording, and so left out of the archive. The manifest still lists them.
    """
    files = [p for p in upload.iterdir() if p.is_file()] if upload.is_dir() else [upload]
    if len(files) != 1 or files[0].suffix != ".hexcap":
        raise ValueError("bundle input must be exactly one .hexcap archive")
    live = upload / LIVE_DIR if upload.is_dir() else None
    segments = sorted(live.glob("*.hexseg")) if live is not None and live.is_dir() else []
    return files[0], segments


def unpack(archive: Path, destination: Path, segments: Sequence[Path] = ()) -> Bundle:
    destination.mkdir(parents=True, exist_ok=False)
    try:
        total = 0
        seen: set[str] = set()
        with tarfile.open(archive, mode="r|") as tar:
            for member in tar:
                name = safe_name(member.name)
                if not member.isfile() or member.issparse() or name in seen:
                    raise ValueError("bundle contains a link, duplicate or special member")
                seen.add(name)
                total += member.size
                if total > MAX_BYTES or len(seen) > 4 * MAX_FRAMES + 4:
                    raise ValueError("bundle exceeds resource limits")
                source = tar.extractfile(member)
                if source is None:
                    raise ValueError("missing archive member")
                with source, (destination / name).open("xb") as target:
                    shutil.copyfileobj(source, target, length=1024 * 1024)
        # Always: a shortened archive whose segments were all lost has none.
        total += fill_from_segments(destination, seen, segments, MAX_BYTES - total)
        return read_bundle(destination)
    except Exception:
        shutil.rmtree(destination)
        raise


MAX_SEGMENT = 8 << 20
VIDEO_PIECE = 4 << 20


def segment_members(data: bytes) -> dict[str, bytes]:
    """Read only the phone's bounded USTAR subset. Never interpret PAX/GNU
    extensions, sparse maps or link targets. Validate the whole segment before
    accepting any member, including one preceding a duplicate.
    """
    members: dict[str, bytes] = {}
    offset = 0
    if len(data) > MAX_SEGMENT or len(data) % 512:
        raise ValueError("invalid segment length")
    while offset + 1024 <= len(data):
        header = data[offset : offset + 512]
        if not any(header):
            if any(data[offset:]):
                raise ValueError("invalid segment trailer")
            return members
        if header[257:265] != b"ustar\x0000" or header[156:157] != tarfile.REGTYPE:
            raise ValueError("expected a USTAR regular file")
        member = tarfile.TarInfo.frombuf(header, "ascii", "strict")
        name = safe_name(member.name)
        offset += 512
        end = offset + member.size
        if (
            name in members
            or name == "manifest.json"
            or len(members) >= 512
            or member.size < 1
            or end > len(data) - 1024
        ):
            raise ValueError("invalid segment member")
        members[name] = data[offset:end]
        offset = (end + 511) // 512 * 512
    raise ValueError("missing segment trailer")


def _photo(path: Path) -> tuple[int, dict[str, Any], bytes]:
    """One photo segment, checked against its own sidecar: frame index, sidecar, JPEG."""
    if path.is_symlink() or not path.is_file():
        raise ValueError("invalid photo segment")
    with path.open("rb") as stream:
        members = segment_members(stream.read(MAX_SEGMENT + 1))
    if len(members) != 2:
        raise ValueError("expected a photo and its metadata")
    name = next(iter(members))
    if not re.fullmatch(r"photo_[0-9]{8}\.jpg", name):
        raise ValueError("invalid phone photo name")
    sidecar = members.get(name[:-4] + ".json")
    if not sidecar or len(sidecar) > MAX_LINE:
        raise ValueError("missing photo metadata")
    metadata = json.loads(sidecar)
    record = metadata.get("frame") if isinstance(metadata, dict) else None
    if (
        not isinstance(record, dict)
        or record.get("trackingState") != "normal"
        or not record.get("depth")
    ):
        raise ValueError("photo does not match a tracked RGB-D frame")
    jpeg = members[name]
    if metadata.get("sha256") != hashlib.sha256(jpeg).hexdigest():
        raise ValueError("photo digest mismatch")
    with Image.open(io.BytesIO(jpeg), formats=["JPEG"]) as image:
        if (
            image.size != (record["imageWidth"], record["imageHeight"])
            or image.width * image.height > 4096 * 3072
            or image.mode != "RGB"
            or image.getexif().get(274, 1) != 1
            or not jpeg.endswith(b"\xff\xd9")
        ):
            raise ValueError("photo is not native sensor RGB")
        image.load()
    return int(name[6:14]), metadata, jpeg


def phone_photo(path: Path, capture: Bundle) -> tuple[int, str, bytes]:
    """Read one optional segment. Only the validated archive supplies camera/depth data."""
    index, metadata, jpeg = _photo(path)
    if index >= len(capture.frames) or metadata["frame"] != capture.frames[index]:
        raise ValueError("photo does not match a tracked RGB-D frame")
    return index, metadata["sha256"], jpeg


@dataclass(frozen=True)
class LivePhotos:
    """What a scan still being recorded has sent: photos in time order, and `log`, every
    frame whose pose and LiDAR are both here (the photos' and those in between)."""

    photos: list[dict[str, Any]]
    jpegs: list[bytes]
    log: list[dict[str, Any]]


#: The frames between two photos whose poses one sidecar may carry.
MAX_BETWEEN = 16


def live_photos(photos: Sequence[Path], segments: Sequence[Path], directory: Path) -> LivePhotos:
    """The usable part of a scan with no archive yet; its depth planes go to `directory`.

    The phone's frame log only comes with the archive, so the sidecars supply the poses.
    Nothing here reaches the final build, which reads the archive.
    """
    found: dict[int, tuple[dict[str, Any], bytes]] = {}
    between: dict[int, dict[str, Any]] = {}
    for path in photos:
        try:
            index, metadata, jpeg = _photo(path)
        except (OSError, ValueError, KeyError, TypeError):
            continue
        frame = metadata["frame"]
        if frame.get("index") != index or index in found:
            continue
        found[index] = frame, jpeg
        extra = metadata.get("between")
        for row in extra[:MAX_BETWEEN] if isinstance(extra, list) else ():
            if isinstance(row, dict) and type(row.get("index")) is int:
                between.setdefault(row["index"], row)
    rows = {**between, **{index: frame for index, (frame, _) in found.items()}}
    wanted: dict[str, None] = {}
    for row in rows.values():
        depth = row.get("depth")
        if isinstance(depth, dict):
            wanted.update({safe_name(depth.get(key)): None for key in ("file", "confidence")})
    directory.mkdir(parents=True, exist_ok=True)
    for path in segments:
        try:
            members = segment_members(path.read_bytes()) if path.is_file() else {}
        except (OSError, ValueError, tarfile.TarError):
            continue
        for name, data in members.items():
            if name in wanted:
                (directory / name).write_bytes(data)
    log: list[dict[str, Any]] = []
    first = previous = None
    for index in sorted(rows):
        row = rows[index]
        try:
            first = float(row["timestamp"]) if first is None else first
            shifted = {**row, "index": len(log), "timestamp": float(row["timestamp"]) - first}
            before = -1.0 if previous is None else previous
            now = validate_frame(shifted, len(log), before)
            depth = row["depth"]
            for key in ("file", "confidence"):
                path = directory / depth[key]
                phone_depth.plane(
                    path,
                    integer(depth["width"], "depth width", minimum=1),
                    integer(depth["height"], "depth height", minimum=1),
                    confidence=key == "confidence",
                    inventory_size=path.stat().st_size,
                )
        except (OSError, ValueError, KeyError, TypeError):
            if not log:
                first = None
            continue
        previous = now
        log.append(row)
    kept = [row for row in log if row["index"] in found]
    size = [(row["imageWidth"], row["imageHeight"]) for row in kept]
    same = [row for row, one in zip(kept, size, strict=True) if one == size[0]]
    return LivePhotos(same, [found[row["index"]][1] for row in same], log)


def join_movie(directory: Path, seen: set[str], size: int, digest: str) -> None:
    """Only the finished whole-file digest is authoritative, including rewritten headers."""
    if not 0 < size <= MAX_BYTES:
        raise ArchiveIncompleteError("invalid rgb.mov length")
    checksum = hashlib.sha256()
    with (directory / "rgb.mov").open("xb") as movie:
        for index, offset in enumerate(range(0, size, VIDEO_PIECE)):
            name = f"rgb.mov.part_{index:08d}"
            part = directory / name
            if name not in seen or part.stat().st_size != min(VIDEO_PIECE, size - offset):
                raise ArchiveIncompleteError(f"missing or truncated {name}")
            with part.open("rb") as source:
                while chunk := source.read(1 << 20):
                    checksum.update(chunk)
                    movie.write(chunk)
            part.unlink()
            seen.remove(name)
        if movie.tell() != size or checksum.hexdigest() != digest:
            raise ArchiveIncompleteError("rgb.mov differs from the finished movie")
    seen.add("rgb.mov")


def fill_from_segments(
    destination: Path, seen: set[str], segments: Sequence[Path], budget: int
) -> int:
    """Restore only absent files matching the archive's own size and SHA-256.

    The manifest gives a digest only to members the archive left out. Any of them
    still absent afterwards raises ArchiveIncompleteError.
    """
    manifest_path = destination / "manifest.json"
    if "manifest.json" not in seen or manifest_path.stat().st_size > MAX_MANIFEST:
        return 0
    manifest = json.loads(manifest_path.read_text())
    entries = manifest.get("files") if isinstance(manifest, dict) else None
    if not isinstance(entries, list):
        return 0
    wanted = {
        safe_name(entry.get("path")): (integer(entry.get("bytes"), "bytes"), entry["sha256"])
        for entry in entries
        if isinstance(entry, dict) and entry.get("path") not in seen and "sha256" in entry
    }
    movie = wanted.get("rgb.mov")
    added = 0
    if len(segments) > 4096:
        raise ValueError("too many live segments")
    for segment in segments:
        if not wanted:
            break
        try:
            if segment.is_symlink() or not segment.is_file():
                continue
            with segment.open("rb") as source:
                members = segment_members(source.read(MAX_SEGMENT + 1))
        except (OSError, ValueError, tarfile.TarError):
            # Another copy may survive. read_bundle rejects any remaining hole.
            continue
        for name, payload in members.items():
            # Never replace a piece in the final archive with a stale live copy.
            if movie and name not in seen and re.fullmatch(r"rgb\.mov\.part_[0-9]{8}", name):
                offset = int(name[-8:]) * VIDEO_PIECE
                if len(payload) != min(VIDEO_PIECE, movie[0] - offset):
                    continue
            elif name not in wanted or wanted[name] != (
                len(payload),
                hashlib.sha256(payload).hexdigest(),
            ):
                continue
            added += len(payload)
            if added > budget:
                raise ValueError("bundle exceeds resource limits")
            with (destination / name).open("xb") as target:
                target.write(payload)
            seen.add(name)
            wanted.pop(name, None)
    if movie and "rgb.mov" in wanted:
        join_movie(destination, seen, *movie)
        del wanted["rgb.mov"]
    if wanted:
        raise ArchiveIncompleteError(
            f"{len(wanted)} promised members are in no live segment: "
            + diagnostic_names(set(wanted))
        )
    return added
