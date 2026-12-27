"""Per-scan build artifacts that later builds reuse: poses, depth, mesh, texture, ...

The automatic build after Stop computes camera poses, depth maps, a mesh and a texture
atlas. A Higher quality build of the same scan should start from those and recompute only
what its options change, and a new scan of the same place should register into the
poses already solved. That needs each artifact kept, findable by scan, name and version,
wherever the stage that wants it runs: in a build container, on a GPU box, on a laptop.

So this is a store over the pipeline's own `Transfer` (cloud.py) -- the four methods
every runner already has: `ObjectStoreTransfer` in the worker, `S3Transfer` inside Modal
and `LocalTransfer` in tests. No bucket and no client library here.

Layout, everything of a place under its prefix (credentials are scoped to it):

    places/<scene>/scans/<scan>/artifacts/<name>/<version>/payload     file or directory
    places/<scene>/scans/<scan>/artifacts/<name>/<version>/entry.json  what it is
    places/<scene>/scans/<scan>/artifacts/manifest.json                index of the above

`entry.json` is the truth for one artifact version and is written after its payload, so
an entry never names a payload that is not all there. The manifest is a convenience index
("the newest mesh of this scan") rewritten after each put; two builds of one scan writing
at once can leave it missing an entry, which `latest` then cannot see but `get` with the
version still finds, and the next put repairs.

**Versions** are opaque strings the producer chooses: they must change whenever the
bytes would, so a version is typically the producing stage's recipe version plus a digest
of the inputs and parameters that matter (`fingerprint`). A consumer asking for a version
it can reproduce gets a hit or a miss, never stale bytes.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
import time
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol

#: Names the automatic and Higher quality builds share. Others are allowed; these are
#: the ones agreed between the build and reuse work (2026-12-27).
POSES = "poses"
DEPTH = "depth"
MESH = "mesh"
TEXTURE = "texture"
VIEW_QUALITY = "view-quality"
COVERAGE = "coverage"
KNOWN = (POSES, DEPTH, MESH, TEXTURE, VIEW_QUALITY, COVERAGE)

SCHEMA = "scan-artifacts/1"


class Transfer(Protocol):
    def put(self, key: str, source: Path) -> int: ...
    def get(self, key: str, target: Path) -> int: ...
    def exists(self, key: str) -> bool: ...
    def delete(self, key: str) -> None: ...


@dataclass(frozen=True)
class Entry:
    name: str
    version: str
    key: str
    bytes: int
    created_at: float
    #: What the producer wants a consumer to know: recipe version, parameters, frames.
    meta: dict[str, Any] = field(default_factory=dict)

    @staticmethod
    def read(document: Mapping[str, Any]) -> Entry:
        return Entry(
            name=str(document["name"]),
            version=str(document["version"]),
            key=str(document["key"]),
            bytes=int(document["bytes"]),
            created_at=float(document["created_at"]),
            meta=dict(document.get("meta") or {}),
        )


def fingerprint(*parts: object) -> str:
    """A short stable digest of whatever determines an artifact's bytes."""
    text = json.dumps(parts, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _safe(part: str) -> str:
    if not part or "/" in part or part in (".", ".."):
        raise ValueError(f"not a usable key part: {part!r}")
    return part


class ArtifactStore:
    def __init__(
        self, transfer: Transfer, scene_id: str, scan_id: str, *, clock: Any = time.time
    ) -> None:
        self._transfer = transfer
        self._root = f"places/{_safe(str(scene_id))}/scans/{_safe(str(scan_id))}/artifacts"
        self._clock = clock

    @property
    def root(self) -> str:
        return self._root

    def _base(self, name: str, version: str) -> str:
        return f"{self._root}/{_safe(name)}/{_safe(version)}"

    def put(
        self, name: str, version: str, source: Path, meta: Mapping[str, Any] | None = None
    ) -> Entry:
        """Store `source` (a file or a directory) as `name` at `version`."""
        base = self._base(name, version)
        size = self._transfer.put(f"{base}/payload", source)
        entry = Entry(
            name, version, f"{base}/payload", size, float(self._clock()), dict(meta or {})
        )
        self._write_json(f"{base}/entry.json", asdict(entry))
        self._index(entry)
        return entry

    def entry(self, name: str, version: str) -> Entry | None:
        document = self._read_json(f"{self._base(name, version)}/entry.json")
        return Entry.read(document) if document else None

    def get(self, name: str, version: str, target: Path) -> Entry | None:
        """Restore `name` at `version` to `target`; None (and nothing written) on a miss."""
        found = self.entry(name, version)
        if found is None:
            return None
        self._transfer.get(found.key, target)
        return found

    def latest(self, name: str) -> Entry | None:
        """The newest indexed version of `name`, if any."""
        rows = [e for e in self.entries() if e.name == name]
        return max(rows, key=lambda e: e.created_at) if rows else None

    def entries(self) -> list[Entry]:
        document = self._read_json(f"{self._root}/manifest.json") or {}
        return [Entry.read(row) for row in document.get("entries", [])]

    def delete(self, name: str, version: str) -> None:
        base = self._base(name, version)
        self._transfer.delete(f"{base}/entry.json")
        self._transfer.delete(f"{base}/payload")
        kept = [e for e in self.entries() if (e.name, e.version) != (name, version)]
        self._write_manifest(kept)

    # --- the index ---------------------------------------------------------------

    def _index(self, entry: Entry) -> None:
        kept = [e for e in self.entries() if (e.name, e.version) != (entry.name, entry.version)]
        self._write_manifest([*kept, entry])

    def _write_manifest(self, entries: list[Entry]) -> None:
        document = {"schema": SCHEMA, "entries": [asdict(e) for e in entries]}
        self._write_json(f"{self._root}/manifest.json", document)

    def _write_json(self, key: str, document: Mapping[str, Any]) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / "doc.json"
            path.write_text(json.dumps(document, sort_keys=True))
            self._transfer.put(key, path)

    def _read_json(self, key: str) -> dict[str, Any] | None:
        if not self._transfer.exists(key):
            return None
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / "doc.json"
            if not self._transfer.get(key, path) or not path.is_file():
                return None
            try:
                document = json.loads(path.read_text())
            except ValueError:
                return None
        return document if isinstance(document, dict) else None
