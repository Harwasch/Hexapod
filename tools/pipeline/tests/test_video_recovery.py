"""Exercise the phone's repair and the worker's archive reader together."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

import capture_bundle


def test_repaired_phone_archive(tmp_path: Path) -> None:
    swift = shutil.which("swift")
    if swift is None:
        pytest.skip("requires the Linux Swift toolchain")
    root = Path(__file__).resolve().parents[3]
    archive = tmp_path / "fixture.hexcap"
    scratch = root / ".swift-scratch"
    command = [
        swift,
        "test",
        "--package-path",
        str(root / "apps/ios/App"),
        "--scratch-path",
        str(scratch / "App"),
        "--cache-path",
        str(scratch / "spm-cache"),
        "--jobs",
        "2",
        "--no-parallel",
        "--disable-sandbox",
        "--filter",
        "recoveredFixtureArchive",
    ]
    if shutil.which("ld.lld"):
        command += ["-Xswiftc", "-use-ld=lld"]
    if heavy := shutil.which("heavy"):
        command.insert(0, heavy)
    subprocess.run(
        command,
        check=True,
        env={**os.environ, "RECOVERED_FIXTURE_ARCHIVE": str(archive)},
    )
    bundle = capture_bundle.unpack(archive, tmp_path / "unpacked")  # calls read_bundle
    assert bundle.manifest["recovered"]["samplesWithoutRows"] == 1
    assert bundle.manifest["depthFrameCount"] == 23
    assert len(bundle.frames) == 24
    assert bundle.frames[-1]["trackingState"] == "notAvailable"
    assert "depth" not in bundle.frames[-1]
    assert bundle.frames[22]["depth"]["file"] == "depth_00000022.f16"
