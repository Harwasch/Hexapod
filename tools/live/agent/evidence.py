"""Separate training capabilities from the judge before constructing any tools."""

import io
import struct
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any

import numpy as np
from PIL import Image

from agent import held_split
from agent.geometry import Frame
from agent.rendering import photo
from buildup.places import unpack

LONGEST = 1024
from protocol import Packet

Row = dict[str, Any]


def simulated_sensors(snapshot: Row) -> set[str]:
    """A device's older frames still reference its pre-reconnect sensor IDs."""
    return {
        sid
        for sensor in snapshot["sensors"]
        if sensor["simulated"]
        for sid in (sensor["id"], *sensor.get("aliases", []))
    }


def bounded(blob: bytes) -> bytes:
    """Real phone keyframes carry photos past 1024 px. Intrinsics are normalized, so
    shrinking the JPEG keeps the camera model; the depth grid is untouched."""
    _, w, h = struct.unpack_from("<4sHH", blob)
    start = 24 + 2 * w * h
    with Image.open(io.BytesIO(blob[start:]), formats=["JPEG"]) as image:
        if max(image.size) <= LONGEST:
            return blob
        scale = LONGEST / max(image.size)
        size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
        out = io.BytesIO()
        image.convert("RGB").resize(size, Image.Resampling.LANCZOS).save(out, "JPEG", quality=92)
    return blob[:start] + out.getvalue()


def stored_digest(headers: Mapping[str, str]) -> bytes:
    """The API's held-out split input. Without it the runner cannot know the side: refuse."""
    try:
        digest = bytes.fromhex(headers[held_split.HEADER])
    except (KeyError, ValueError):
        raise ValueError("preview without its stored keyframe digest") from None
    if len(digest) != 32:
        raise ValueError("preview without its stored keyframe digest")
    return digest


def decode(
    row: Row, blob: bytes, simulated: bool = False, stored_digest: bytes | None = None
) -> Frame:
    raw = unpack(row, bounded(blob))
    w, h = raw.rgb.shape[1::-1]
    return Frame(
        row["id"],
        tuple(raw.pose),
        tuple(raw.k * [w, h, w, h]),
        raw.rgb,
        raw.depth,
        simulated,
        row.get("createdAt", ""),
        stored_digest,
    )


def region(f: Frame) -> str:
    # A 3 m horizontal cell at the observed surface, not at the phone.
    p = np.median(f.points(), axis=0)
    return ",".join(str(int(x)) for x in np.floor(p[[0, 2]] / 3))


def ready(frames: list[Frame]) -> bool:
    directions: list[np.ndarray] = []
    for f in frames:
        centre = np.median(f.points(), axis=0)
        ray = centre - f.pose[:3]
        if np.linalg.norm(ray) == 0:
            continue
        ray /= np.linalg.norm(ray)
        if all(ray @ other < np.cos(np.deg2rad(10)) for other in directions):
            directions.append(ray)
    return len(directions) >= 3


@dataclass
class Window:
    training: list[Frame]
    held: list[Frame]

    @classmethod
    def split(cls, frames: list[Frame]) -> "Window":
        train: list[Frame] = []
        held: list[Frame] = []
        seen = set()
        for f in frames:
            if f.depth is None or np.count_nonzero(f.depth) < 24:
                continue
            # Same pixels are used once.
            pixels = sha256(f.image.tobytes()).digest()
            if pixels in seen:
                continue
            seen.add(pixels)
            # The API's split (`held_split`): the digest of the stored keyframe bytes, so
            # a frame held out here was never served to a customer's agent for training.
            # Pixels decide only for frames that never came from the API (tests, replays
            # of saved folders).
            digest = f.stored_digest if f.stored_digest is not None else pixels
            (held if held_split.held(digest) else train).append(f)
        return cls(train, held)

    def training_chunks(self) -> list[Packet]:
        """Rebuild the preview from training rays. A fused ARKit anchor's timestamp
        is its last transmission and says nothing about its contributing views.
        """
        chunks: list[Packet] = []
        # Match the geometry helper's 16k sample budget across the window.
        # Full resolution remains available for each frame via see(kind="mesh").
        per_view = 16_000 // max(1, len(self.training))
        for frame in self.training:
            surface = photo(frame)
            faces = surface.faces
            if len(faces) > per_view:
                faces = faces[np.linspace(0, len(faces) - 1, per_view, dtype=int)]
            ms = (
                int(datetime.fromisoformat(frame.created_at).timestamp() * 1000)
                if frame.created_at
                else 0
            )
            # Even with no shared vertices 256 triangles fit a v1 data packet.
            for start in range(0, len(faces), 256):
                vertices, indices = np.unique(
                    faces[start : start + 256].ravel(), return_inverse=True
                )
                chunks.append(
                    Packet(
                        "add",
                        ms,
                        tuple(surface.vertices[vertices, :3].ravel().tolist()),
                        anchor=len(chunks),
                        indices=tuple(indices.tolist()),
                    )
                )
        return chunks

    def next_job(self, snapshot: Row, status: Row) -> Row | None:
        now = datetime.now(UTC)
        head = snapshot["scene"]
        if head.get("stoppedAt") and not head.get("keepImproving"):
            return None
        for expiry in (status.get("retryAt"), (status.get("lease") or {}).get("expires")):
            if expiry and datetime.fromisoformat(expiry) > now:
                return None
        groups: dict[str, list[Frame]] = {}
        for f in self.training:
            groups.setdefault(region(f), []).append(f)
        held_regions: dict[str, list[str]] = {}
        for f in self.held:
            held_regions.setdefault(region(f), []).append(f.ref)
        eligible = {k: v for k, v in groups.items() if k in held_regions and ready(v)}
        task = next(
            (
                t
                for t in status.get("tasks", [])
                if datetime.fromisoformat(t["due"]) <= now
                and (not t.get("region") or t["region"] in eligible)
            ),
            None,
        )
        scan = snapshot.get("scans", [])
        for key, views in eligible.items():
            if task and task.get("region") and task["region"] != key:
                continue
            changes = [
                e["id"] for e in snapshot["events"] if e["kind"] not in ("arrived", "departed")
            ]
            fingerprint = sha256(
                "\n".join([*(v.ref for v in views), *held_regions[key], *changes]).encode()
            ).hexdigest()
            if task or status.get("completed", {}).get(key) != fingerprint:
                return {
                    "region": key,
                    "fingerprint": fingerprint,
                    "task": task["id"] if task else None,
                    "scan": scan[-1]["id"] if scan else None,
                }
        return None
