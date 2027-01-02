"""A wall with one hole, seen through made-up phone cameras."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, cast

import numpy as np
import pytest
from test_fill_depth import CAMERA, H, W, dmap
from test_more_partners import Stub

import fill_depth
import guess_fill
import model_scan
import more_partners
import sfm
from contracts import StageContext

HOLE = np.s_[20:52, 32:64]


def _model(stub: Stub, code: str) -> None:
    script = stub.work_dir / "predict"
    script.write_text(f"#!{sys.executable}\n{code}\n")
    script.chmod(0o700)


@pytest.fixture
def wall(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Stub:
    stub = Stub(tmp_path)
    stub.params = {"threads": 2, "fill_guess": True}
    images = []
    for i in range(4):
        name = f"{i}.jpg"
        images.append(sfm.Image(i, name, (1, 0, 0, 0), (0, 0, 0), 1, 0, 0))
        plane = dmap(np.full((H, W), 4.0))
        plane.image = name.encode()
        plane.depth[HOLE] = 0
        # Unsampled pixels, one from LiDAR and one from the photo.
        plane.depth[35, 45:47] = (4.3, 4.1)
        assert plane.confidence is not None
        plane.confidence[35, 45] = fill_depth.CONFIDENCE
        fill_depth.write_dmap(tmp_path / f"depth{i}.dmap", plane)
    monkeypatch.setattr(sfm, "_read_images", lambda _: tuple(reversed(images)))
    monkeypatch.setattr(sfm, "_read_cameras", lambda _: (CAMERA,))
    monkeypatch.setenv("GUESS_PYTHON", str(tmp_path / "predict"))
    _model(
        stub,
        """
import os
import numpy as np
assert os.getsid(0) == os.getpid()
assert os.environ["HF_HUB_OFFLINE"] == "1"
with np.load("cameras.npz") as cameras:
    assert cameras["names"].tolist() == ["0.jpg", "1.jpg", "2.jpg", "3.jpg"]
    assert np.array_equal(cameras["extrinsics"][1], np.eye(4))
    assert cameras["intrinsics"][0, 0, 0] == 1400
np.save("depth.npy", np.full((4, 12, 16), 3.0, np.float32))
""",
    )
    return stub


def run(stub: Stub, measured: float | None = None) -> None:
    guesser = guess_fill.Guesser(cast(StageContext, stub))
    guesser.start()
    guesser.fill(measured, threads=2)


def before(stub: Stub) -> list[bytes]:
    return [p.read_bytes() for p in more_partners.maps(stub.work_dir)]


@pytest.mark.parametrize("measured", [None, 3.0])
def test_a_shared_hole_takes_the_surrounding_wall_without_lidar(
    wall: Stub, measured: float | None
) -> None:
    paths = more_partners.maps(wall.work_dir)
    for path in paths:
        plane = fill_depth.read_dmap(path)
        plane.depth *= measured or 1.0
        fill_depth.write_dmap(path, plane)
    old = fill_depth.read_dmap(paths[0])
    run(wall, measured)
    for path in paths:
        got = fill_depth.read_dmap(path)
        hole = old.depth == 0
        # The far corner has just 1/4 support. The fit requires more.
        hole[50:52, 62:64] = False
        np.testing.assert_allclose(got.depth[hole], 4 * (measured or 1.0))
        assert got.normal is not None and got.confidence is not None
        assert old.normal is not None and old.confidence is not None
        np.testing.assert_array_equal(got.confidence[hole], np.float32(fill_depth.CONFIDENCE))
        np.testing.assert_allclose(np.linalg.norm(got.normal[hole], axis=1), 1, atol=1e-6)
        assert (got.normal[hole, 2] < 0).all()
        for new, was in (
            (got.depth, old.depth),
            (got.confidence, old.confidence),
            (got.normal, old.normal),
        ):
            np.testing.assert_array_equal(new[~hole], was[~hole])
    report = json.loads(wall.lines[-1].removeprefix("guess fill: "))
    assert report["filledShare"] == round(1018 / 1022, 4) and report["photosFilled"] == 4
    assert set(report["seconds"]) == {
        "model",
        "read",
        "votes",
        "fit",
        "placeAndLook",
        "stage",
        "write",
    }


def test_two_photos_seeing_past_a_guess_leave_it_empty(wall: Stub) -> None:
    for path in more_partners.maps(wall.work_dir)[2:]:
        plane = fill_depth.read_dmap(path)
        plane.depth[HOLE] = 4.4
        fill_depth.write_dmap(path, plane)
    saved = before(wall)
    run(wall)
    assert saved == before(wall)
    assert json.loads(wall.lines[-1].removeprefix("guess fill: "))["rejected"]["past"] > 0


def test_one_lidar_view_sees_past_the_other_guesses_even_beyond_five_metres(wall: Stub) -> None:
    depth = np.full((48, 64), 6, np.float32)
    sure = np.full(depth.shape, 2, np.uint8)
    assert not fill_depth.trusted(depth, sure).any()
    assert fill_depth.trusted(depth, sure, reach=7).all()
    planes: dict[str, Any] = {"0.depth": depth, "0.confidence": sure}
    np.savez(wall.work_dir / "lidar.npz", **planes)
    run(wall)
    first, *others = more_partners.maps(wall.work_dir)
    assert fill_depth.read_dmap(first).depth[32, 48] == 4
    for path in others:
        assert fill_depth.read_dmap(path).depth[32, 48] == 0
    assert json.loads(wall.lines[-1].removeprefix("guess fill: "))["rejected"]["lidarPast"] > 0


@pytest.mark.parametrize("failure", ["unset", "exit", "hung", "stage", "replace"])
def test_failures_preserve_all_map_bytes(
    wall: Stub, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    if failure == "unset":
        monkeypatch.delenv("GUESS_PYTHON")
    if failure == "exit":
        _model(wall, "raise SystemExit(3)")
    if failure == "hung":
        monkeypatch.setattr(guess_fill, "TIMEOUT_S", 0.2)
        _model(wall, "import time; time.sleep(30)")
    if failure in {"stage", "replace"}:
        replace = Path.replace

        def fail(path: Path, target: Path) -> Path:
            if target.name == "depth1.dmap" and (
                (failure == "stage" and path.suffix == ".tmp")
                or (
                    failure == "replace"
                    and target.parent == wall.work_dir
                    and path.parent.name != "originals"
                )
            ):
                raise OSError("write failed")
            return replace(path, target)

        monkeypatch.setattr(Path, "replace", fail)
    saved = before(wall)
    run(wall)
    assert saved == before(wall)
    assert sum("skipped" in line for line in wall.lines) == 1 and "skipped" in wall.lines[-1]
    if failure == "hung":
        assert "timed out" in wall.lines[0]


def test_depth_that_fails_beside_the_model_gets_the_card_to_itself(
    wall: Stub, monkeypatch: pytest.MonkeyPatch
) -> None:
    _model(wall, "import time; time.sleep(30)")
    for path in more_partners.maps(wall.work_dir):
        path.unlink()
    children = []
    start, ordinary = guess_fill.Guesser.start, wall.run

    def launch(guesser: guess_fill.Guesser) -> None:
        start(guesser)
        assert guesser._child is not None
        children.append(guesser._child)

    def depth(argv: list[str]) -> None:
        ordinary(argv)
        if argv[0] == "DensifyPointCloud" and "--fusion-mode" in argv:
            half = wall.work_dir / "depth0000.dmap"
            assert not half.exists()
            half.write_bytes(b"half")
            if children[0].poll() is None:
                raise subprocess.CalledProcessError(1, argv)

    wall.params["refine"] = False
    monkeypatch.setattr(guess_fill.Guesser, "start", launch)
    monkeypatch.setattr(wall, "run", depth)
    model_scan.openmvs(cast(StageContext, wall))
    runs = [c for c in wall.commands if "--fusion-mode" in c]
    assert len(runs) == 2 and runs[0] == runs[1]
    assert wall.commands[-1][0] == "TextureMesh"
    assert sum("estimating again without it" in line for line in wall.lines) == 1


def test_depth_that_fails_alone_still_fails(wall: Stub, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(argv: list[str]) -> None:
        wall.commands.append(argv)
        raise subprocess.CalledProcessError(1, argv)

    monkeypatch.setattr(wall, "run", fail)
    guesser = guess_fill.Guesser(cast(StageContext, wall))
    with pytest.raises(subprocess.CalledProcessError):
        guesser.beside(["DensifyPointCloud"])
    assert len(wall.commands) == 1


def test_raising_before_fill_reaps_the_process_group(
    wall: Stub, monkeypatch: pytest.MonkeyPatch
) -> None:
    _model(wall, "import time; time.sleep(30)")
    child = []
    start = guess_fill.Guesser.start

    def launch(guesser: guess_fill.Guesser) -> None:
        start(guesser)
        assert guesser._child is not None
        child.append(guesser._child)

    def abort(command: list[str]) -> None:
        if command[0] == "InterfaceCOLMAP":
            raise RuntimeError("aborted")

    monkeypatch.setattr(guess_fill.Guesser, "start", launch)
    monkeypatch.setattr(wall, "run", abort)
    with pytest.raises(RuntimeError, match="aborted"):
        model_scan.openmvs(cast(StageContext, wall))
    assert child[0].poll() is not None
    with pytest.raises(ProcessLookupError):
        os.killpg(child[0].pid, 0)


def test_camera_motion_and_the_votes_are_in_metres(
    wall: Stub, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Move 30 cm back between views. In the reconstruction that is 0.6 units.
    images = []
    for i, path in enumerate(more_partners.maps(wall.work_dir)):
        plane = fill_depth.read_dmap(path)
        z = (i - 1) * 0.6
        images.append(sfm.Image(i, plane.name, (1, 0, 0, 0), (0, 0, z), 1, 0, 0))
        plane.depth[plane.depth > 0] = 8.0 + z
        fill_depth.write_dmap(path, plane)
    monkeypatch.setattr(sfm, "_read_images", lambda _: images)
    run(wall, measured=2.0)
    for i, path in enumerate(more_partners.maps(wall.work_dir)):
        got = fill_depth.read_dmap(path)
        assert got.depth[32, 48] == pytest.approx(8.0 + (i - 1) * 0.6)


def test_long_range_uses_the_same_frame_scale_as_the_first_fill(wall: Stub) -> None:
    # On the left, 4 m of LiDAR match 4.16 units of photo depth. In the middle,
    # the same camera's 6 m then see past the other photos' 6-unit guesses by 24 cm.
    for path in more_partners.maps(wall.work_dir):
        plane = fill_depth.read_dmap(path)
        plane.depth.fill(6.0)
        plane.depth[:, :24] = 4.16
        plane.depth[HOLE] = 0
        fill_depth.write_dmap(path, plane)
    depth = np.full((H, W), 6, np.float32)
    depth[:, :22] = 4
    planes: dict[str, Any] = {"0.depth": depth, "0.confidence": np.full(depth.shape, 2, np.uint8)}
    np.savez(wall.work_dir / "lidar.npz", **planes)
    wall.params.update(fill_lidar=True, refine=False)
    model_scan.openmvs(cast(StageContext, wall), measured=1.0)
    first, *others = more_partners.maps(wall.work_dir)
    assert fill_depth.read_dmap(first).depth[32, 48] == 6
    assert all(fill_depth.read_dmap(path).depth[32, 48] == 0 for path in others)
    report = next(line for line in wall.lines if line.startswith("guess fill: "))
    assert json.loads(report.removeprefix("guess fill: "))["rejected"]["lidarPast"] > 0


def test_lidar_can_fit_where_the_model_has_no_depth(wall: Stub) -> None:
    planes: dict[str, Any] = {}
    for i in range(4):
        planes[f"{i}.depth"] = np.full((48, 64), 6, np.float32)
        planes[f"{i}.confidence"] = np.full((48, 64), 2, np.uint8)
    np.savez(wall.work_dir / "lidar.npz", **planes)
    for path in more_partners.maps(wall.work_dir):
        plane = fill_depth.read_dmap(path)
        plane.depth[plane.depth > 0] = 6
        fill_depth.write_dmap(path, plane)
    _model(wall, 'import numpy as np; np.save("depth.npy", np.zeros((4, 8, 8), np.float32))')
    run(wall)
    for path in more_partners.maps(wall.work_dir):
        assert fill_depth.read_dmap(path).depth[32, 48] == 6


@pytest.mark.parametrize("only_lidar", [True, False], ids=["no-photo-ties", "beyond-eight-metres"])
def test_a_guess_needs_photo_ties_and_must_stay_in_range(wall: Stub, only_lidar: bool) -> None:
    for path in more_partners.maps(wall.work_dir):
        plane = fill_depth.read_dmap(path)
        if only_lidar:
            assert plane.confidence is not None
            plane.confidence[plane.depth > 0] = fill_depth.CONFIDENCE
        else:
            # The model gives 3.0. It is the fitted depth that must be in range.
            plane.depth[plane.depth > 0] = 9.0
        fill_depth.write_dmap(path, plane)
    saved = before(wall)
    run(wall)
    assert before(wall) == saved
    assert json.loads(wall.lines[-1].removeprefix("guess fill: "))["photosFilled"] == 0
