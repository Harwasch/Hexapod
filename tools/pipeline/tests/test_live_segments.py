"""Members uploaded live (segments) are put back beside a shorter archive."""

from __future__ import annotations

import hashlib
import io
import json
import tarfile
from pathlib import Path

import pytest

import capture_bundle

SOURCE = Path(__file__).resolve().parents[3] / "apps/ios/Fixtures/bundles/yard-small/bundle"


def tar(target: Path, members: dict[str, bytes]) -> Path:
    with tarfile.open(target, "w", format=tarfile.USTAR_FORMAT) as archive:
        for name, data in members.items():
            entry = tarfile.TarInfo(name)
            entry.size = len(data)
            archive.addfile(entry, io.BytesIO(data))
    return target


def split(upload: Path) -> tuple[dict[str, bytes], list[str]]:
    """The fixture's archive minus half its depth members, which go to two segments."""
    files = {p.name: p.read_bytes() for p in SOURCE.iterdir()}
    depth = sorted(n for n in files if n.startswith("depth_"))
    live = depth[: len(depth) // 2]
    manifest = json.loads(files["manifest.json"])
    for entry in manifest["files"]:
        if entry["path"] in live:
            entry["sha256"] = hashlib.sha256(files[entry["path"]]).hexdigest()
    files["manifest.json"] = json.dumps(manifest).encode()
    upload.mkdir()
    tar(upload / "capture.hexcap", {n: d for n, d in files.items() if n not in live})
    (upload / capture_bundle.LIVE_DIR).mkdir()
    half = len(live) // 2
    tar(upload / "live/a.hexseg", {n: files[n] for n in live[:half]})
    tar(upload / "live/b.hexseg", {n: files[n] for n in live[half:]})
    return files, live


def test_assembled_bundle_has_every_member(tmp_path: Path) -> None:
    files, live = split(tmp_path / "upload")
    archive, segments = capture_bundle.bundle_input(tmp_path / "upload")
    assert archive.name == "capture.hexcap" and len(segments) == 2
    unpacked = capture_bundle.unpack(archive, tmp_path / "out", segments)
    assert live and {p.name for p in unpacked.directory.iterdir()} == set(files)
    for name in live:
        assert (unpacked.directory / name).read_bytes() == files[name]


def test_missing_segment_asks_for_the_full_archive(tmp_path: Path) -> None:
    split(tmp_path / "upload")
    (tmp_path / "upload/live/b.hexseg").unlink()
    archive, segments = capture_bundle.bundle_input(tmp_path / "upload")
    with pytest.raises(capture_bundle.ArchiveIncompleteError, match=r"^archive_incomplete: "):
        capture_bundle.unpack(archive, tmp_path / "out", segments)
    assert not (tmp_path / "out").exists()


def test_every_segment_lost_still_asks_for_the_full_archive(tmp_path: Path) -> None:
    split(tmp_path / "upload")
    for segment in (tmp_path / "upload/live").iterdir():
        segment.unlink()
    archive, segments = capture_bundle.bundle_input(tmp_path / "upload")
    assert segments == []
    with pytest.raises(capture_bundle.ArchiveIncompleteError):
        capture_bundle.unpack(archive, tmp_path / "out", segments)


def test_a_corrupt_only_copy_asks_for_the_full_archive(tmp_path: Path) -> None:
    split(tmp_path / "upload")
    segment = tmp_path / "upload/live/a.hexseg"
    members = capture_bundle.segment_members(segment.read_bytes())
    tar(segment, {name: b"x" * len(data) for name, data in members.items()})
    archive, segments = capture_bundle.bundle_input(tmp_path / "upload")
    with pytest.raises(capture_bundle.ArchiveIncompleteError, match=sorted(members)[0]):
        capture_bundle.unpack(archive, tmp_path / "out", segments)


def test_segments_never_add_or_replace_members(tmp_path: Path) -> None:
    files, live = split(tmp_path / "upload")
    # A wrong-size copy, an undeclared file and a member the archive already carries.
    tar(
        tmp_path / "upload/live/0.hexseg",
        {live[0]: b"x", "extra.bin": b"y", "frames.jsonl": b"z"},
    )
    archive, segments = capture_bundle.bundle_input(tmp_path / "upload")
    unpacked = capture_bundle.unpack(archive, tmp_path / "out", segments)
    assert (unpacked.directory / live[0]).read_bytes() == files[live[0]]
    assert (unpacked.directory / "frames.jsonl").read_bytes() == files["frames.jsonl"]
    assert not (unpacked.directory / "extra.bin").exists()
    manifest = json.loads((unpacked.directory / "manifest.json").read_text())
    assert len(manifest["files"]) == len(files) - 1


def test_input_without_segments_is_unchanged(tmp_path: Path) -> None:
    upload = tmp_path / "upload"
    upload.mkdir()
    tar(upload / "capture.hexcap", {})
    assert capture_bundle.bundle_input(upload) == (upload / "capture.hexcap", [])
    (upload / "other.hexcap").write_bytes(b"")
    with pytest.raises(ValueError, match="exactly one"):
        capture_bundle.bundle_input(upload)


def test_same_size_corruption_cannot_replace_a_live_member(tmp_path: Path) -> None:
    files, live = split(tmp_path / "upload")
    tar(tmp_path / "upload/live/0.hexseg", {live[0]: b"x" * len(files[live[0]])})
    archive, segments = capture_bundle.bundle_input(tmp_path / "upload")
    unpacked = capture_bundle.unpack(archive, tmp_path / "out", segments)
    assert (unpacked.directory / live[0]).read_bytes() == files[live[0]]


@pytest.mark.parametrize("name", ["/tmp/x", "..", "../x", "dir/name", "manifest.json"])
def test_segment_paths_are_flat_and_unreserved(tmp_path: Path, name: str) -> None:
    with pytest.raises(ValueError):
        capture_bundle.segment_members(tar(tmp_path / "bad", {name: b"x"}).read_bytes())


@pytest.mark.parametrize(
    "kind",
    [
        tarfile.SYMTYPE,
        tarfile.LNKTYPE,
        tarfile.CHRTYPE,
        tarfile.BLKTYPE,
        tarfile.FIFOTYPE,
        tarfile.XHDTYPE,
        tarfile.GNUTYPE_SPARSE,
        tarfile.REGTYPE,
    ],
)
def test_special_and_oversized_segment_members_are_rejected(kind: bytes) -> None:
    item = tarfile.TarInfo("depth.f16")
    item.type = kind
    item.size = 1 << 32
    with pytest.raises(ValueError):
        capture_bundle.segment_members(item.tobuf(format=tarfile.USTAR_FORMAT) + bytes(1024))


def test_duplicate_invalidates_entire_segment(tmp_path: Path) -> None:
    record = tar(tmp_path / "depth", {"depth.u8": b"x"}).read_bytes()[:1024]
    with pytest.raises(ValueError):
        capture_bundle.segment_members(record * 2 + bytes(1024))


@pytest.mark.parametrize("fault", ["none", "missing", "damaged", "short", "bad_tail"])
def test_movie_reassembled_from_archive_and_live(tmp_path: Path, fault: str) -> None:
    files = {p.name: p.read_bytes() for p in SOURCE.iterdir()}
    size = 4 << 20
    movie = b"a" * size + b"b" * size + files.pop("rgb.mov")
    manifest = json.loads(files["manifest.json"])
    entry = next(f for f in manifest["files"] if f["path"] == "rgb.mov")
    entry.update(bytes=len(movie), sha256=hashlib.sha256(movie).hexdigest())
    files["manifest.json"] = json.dumps(manifest).encode()
    files["rgb.mov.part_00000002"] = movie[2 * size :] if fault != "bad_tail" else b"x"
    files["rgb.mov.part_00000000"] = movie[:size]
    archive = tar(tmp_path / "capture.hexcap", files)
    # The live header was rewritten at finish. Archive bytes win.
    segments = [tar(tmp_path / "stale", {"rgb.mov.part_00000000": bytes(size)})]
    if fault != "missing":
        data = {"damaged": bytes(size), "short": b"x"}.get(fault, movie[size : 2 * size])
        segments.append(tar(tmp_path / "middle", {"rgb.mov.part_00000001": data}))
    out = tmp_path / "out"
    if fault == "none":
        capture_bundle.unpack(archive, out, segments)
        assert (out / "rgb.mov").read_bytes() == movie
        assert not list(out.glob("*.part_*"))
    else:
        with pytest.raises(capture_bundle.ArchiveIncompleteError):
            capture_bundle.unpack(archive, out, segments)
        assert not out.exists()
