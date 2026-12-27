from __future__ import annotations

from pathlib import Path

import pytest

from adapters import LocalTransfer
from artifact_store import MESH, POSES, ArtifactStore, fingerprint


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        self.now += 1
        return self.now


@pytest.fixture
def store(tmp_path: Path) -> ArtifactStore:
    return ArtifactStore(LocalTransfer(tmp_path / "bucket"), "scene-a", "scan-1", clock=Clock())


def test_put_then_get_a_directory(store: ArtifactStore, tmp_path: Path) -> None:
    poses = tmp_path / "poses"
    poses.mkdir()
    (poses / "images.txt").write_text("1 0 0 0")
    entry = store.put(POSES, "v18-abc", poses, {"frames": 350})
    assert entry.key == "places/scene-a/scans/scan-1/artifacts/poses/v18-abc/payload"
    out = tmp_path / "out"
    found = store.get(POSES, "v18-abc", out)
    assert found == entry and found.meta == {"frames": 350}
    assert (out / "images.txt").read_text() == "1 0 0 0"


def test_a_miss_writes_nothing(store: ArtifactStore, tmp_path: Path) -> None:
    assert store.get(MESH, "nope", tmp_path / "out") is None
    assert not (tmp_path / "out").exists()
    assert store.latest(MESH) is None


def test_latest_is_the_newest_and_put_replaces_same_version(
    store: ArtifactStore, tmp_path: Path
) -> None:
    glb = tmp_path / "m.glb"
    glb.write_bytes(b"one")
    store.put(MESH, "a", glb)
    glb.write_bytes(b"two!")
    store.put(MESH, "b", glb)
    latest = store.latest(MESH)
    assert latest is not None and latest.version == "b" and latest.bytes == 4
    store.put(MESH, "a", glb)
    assert sorted(e.version for e in store.entries()) == ["a", "b"]
    assert store.latest(MESH).version == "a"  # type: ignore[union-attr]


def test_entry_survives_a_lost_manifest(store: ArtifactStore, tmp_path: Path) -> None:
    glb = tmp_path / "m.glb"
    glb.write_bytes(b"x")
    store.put(MESH, "a", glb)
    (tmp_path / "bucket" / store.root / "manifest.json").unlink()
    assert store.entries() == []
    assert store.get(MESH, "a", tmp_path / "back.glb") is not None


def test_delete(store: ArtifactStore, tmp_path: Path) -> None:
    glb = tmp_path / "m.glb"
    glb.write_bytes(b"x")
    store.put(MESH, "a", glb)
    store.delete(MESH, "a")
    assert store.entry(MESH, "a") is None and store.entries() == []


def test_keys_cannot_escape_the_scan(tmp_path: Path) -> None:
    transfer = LocalTransfer(tmp_path)
    with pytest.raises(ValueError):
        ArtifactStore(transfer, "../other", "scan")
    store = ArtifactStore(transfer, "scene", "scan")
    with pytest.raises(ValueError):
        store.entry("mesh", "a/../../x")


def test_fingerprint_is_stable_and_sensitive() -> None:
    assert fingerprint("v18", {"a": 1, "b": 2}) == fingerprint("v18", {"b": 2, "a": 1})
    assert fingerprint("v18", {"a": 1}) != fingerprint("v18", {"a": 2})
