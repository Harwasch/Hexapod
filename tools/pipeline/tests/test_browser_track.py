"""A browser recording's size and position: the live track's, whatever COLMAP's frame was."""

from __future__ import annotations

import json
import struct
from pathlib import Path

import numpy as np
import pytest

import browser_track
import sfm
from contracts import StageContext, StageOutcome
from plan import plan_recipe
from recipe import load_recipe
from synthetic_scene import look_at, write_model

FLIP = browser_track.FLIP
#: COLMAP's arbitrary frame: a third of the size, turned and shifted.
TRUE = sfm.Similarity(
    3.0,
    sfm.quat_to_matrix((0.7, 0.3, -0.5, 0.2)),
    np.array([1.0, -2.0, 0.5]),
)


def walk(count: int = 40) -> list[tuple[np.ndarray, np.ndarray]]:
    """World-to-camera (OpenCV) and centre in the place: metres, +Y up, 1.5 m high."""
    out = []
    for i in range(count):
        angle = 1.5 * np.pi * i / count
        centre = np.array([2 * np.cos(angle), 1.5 + 0.1 * np.sin(5 * angle), 2 * np.sin(angle)])
        out.append((look_at(centre, np.array([0, 1.0, 0]), np.array([0, 1.0, 0])), centre))
    return out


def solved(directory: Path, cameras: list[tuple[np.ndarray, np.ndarray]]) -> Path:
    """The same walk as COLMAP hands it back, with a floor of points."""
    back = [
        (r @ TRUE.rotation, TRUE.rotation.T @ (c - TRUE.translation) / TRUE.scale)
        for r, c in cameras
    ]
    write_model(directory, back)
    grid = np.linspace(-4, 4, 60)
    floor = np.array([[x, 0.0, z] for x in grid for z in grid])
    points = (floor - TRUE.translation) @ TRUE.rotation / TRUE.scale
    with (directory / "points3D.bin").open("wb") as handle:
        handle.write(struct.pack("<Q", len(points)))
        for i, xyz in enumerate(points):
            handle.write(struct.pack("<Q3d3Bd", i + 1, *xyz, 9, 9, 9, 0.5) + struct.pack("<Q", 0))
    (directory / "poses.json").write_text(json.dumps({"registered": len(cameras)}))
    return directory


def live(
    cameras: list[tuple[np.ndarray, np.ndarray]], noise: float = 0.0, step: int = 1
) -> list[dict[str, object]]:
    rng = np.random.default_rng(1)
    rows = []
    for i in range(0, len(cameras), step):
        rotation, centre = cameras[i]
        c2w = np.eye(4)
        c2w[:3, :3] = rotation.T @ FLIP
        c2w[:3, 3] = centre + rng.normal(0, noise, 3)
        rows.append({"t": i * 0.25, "c2w": c2w.ravel().tolist()})
    return rows


def context(tmp_path: Path, count: int, seed_rows: object = None, **params: object) -> StageContext:
    from stages import POSES

    frames = [{"name": f"frame_{i:04d}.jpg", "offsetS": i * 0.25} for i in range(count)]
    meta = {"frames": frames, **({"seedPoses": seed_rows} if seed_rows else {})}
    (tmp_path / "frames_meta.json").write_text(json.dumps(meta))
    return StageContext(
        recipe="browser-mesh",
        run_id="test",
        stage_id="pose",
        impl="browser_poses",
        params=params,
        attempt=1,
        gpu_tier="cpu4",
        out_dir=tmp_path / "out",
        work_dir=tmp_path / "work",
        checkpoint_dir=tmp_path / "checkpoint",
        log_path=tmp_path / "log.txt",
        checkpoint_key="key",
        attempts_path=tmp_path / "attempts.json",
        _inputs={"frames_meta.json": tmp_path / "frames_meta.json"},
        _produces={"poses": POSES},
    )


def error(directory: Path, cameras: list[tuple[np.ndarray, np.ndarray]]) -> np.ndarray:
    model = sfm.read_model(directory)
    assert len(model.images) == len(cameras)
    for image, (rotation, _) in zip(model.images, cameras, strict=True):
        assert sfm.rotation_angle_deg(image.rotation, rotation) < 8
    return np.asarray(np.linalg.norm(model.centres() - np.array([c for _, c in cameras]), axis=1))


def test_measured_browser_poses_put_the_model_back_exactly(tmp_path: Path) -> None:
    cameras = walk()
    ctx = context(tmp_path, len(cameras), live(cameras))
    out = solved(ctx.output("poses"), cameras)
    result = browser_track.place(ctx, StageOutcome(summary="40/40"))
    assert error(out, cameras).max() < 1e-6
    # The points moved with the cameras: the floor is the floor again.
    assert np.abs(sfm.read_points(out)[:, 1]).max() < 1e-6
    document = json.loads((out / "poses.json").read_text())
    assert document["registered"] == 40 and document["scale"]["metric"] is True
    assert result.metrics["sizeFrom"] == "webxr"
    assert result.metrics["metresPerUnit"] == pytest.approx(3.0)


def test_a_noisy_live_track_that_restarted_still_sizes_it(tmp_path: Path) -> None:
    """12 cm of noise at the live keyframe rate, and a first quarter from a track that was
    lost: turned half round and somewhere else."""
    cameras = walk()
    rows = live(cameras, noise=0.07, step=2)
    turned = np.eye(4)
    turned[:3, :3] = np.diag([-1.0, 1.0, -1.0])
    turned[:3, 3] = [5, 0, 5]
    for row in rows[:5]:
        row["c2w"] = (turned @ np.array(row["c2w"]).reshape(4, 4)).ravel().tolist()
    ctx = context(tmp_path, len(cameras), track=rows)
    out = solved(ctx.output("poses"), cameras)
    result = browser_track.place(ctx, StageOutcome())
    assert result.metrics["sizeFrom"] == "live-estimate"
    assert result.metrics["metresPerUnit"] == pytest.approx(3.0, rel=0.05)
    assert np.median(error(out, cameras)) < 0.12
    assert json.loads((out / "poses.json").read_text())["scale"]["metric"] is False


def test_without_a_track_the_size_comes_from_how_high_a_phone_is_held(tmp_path: Path) -> None:
    cameras = walk()
    ctx = context(tmp_path, len(cameras))
    out = solved(ctx.output("poses"), cameras)
    result = browser_track.place(ctx, StageOutcome())
    assert result.metrics["sizeFrom"] == "camera-height"
    assert result.metrics["metresPerUnit"] == pytest.approx(3.0, rel=0.1)
    # Level, and starting where a live track starts.
    points = sfm.read_points(out)
    assert np.ptp(points[:, 1]) < 0.1 * np.ptp(points[:, 0])
    assert np.allclose(sfm.read_model(out).images[0].centre, 0, atol=1e-9)


def test_a_track_from_another_walk_is_refused_and_an_unsized_model_fails(tmp_path: Path) -> None:
    cameras = walk()
    rng = np.random.default_rng(3)
    rows = live(cameras)
    for row in rows:
        c2w = np.array(row["c2w"]).reshape(4, 4)
        c2w[:3, 3] = rng.normal(0, 2, 3)
        row["c2w"] = c2w.ravel().tolist()
    ctx = context(tmp_path, len(cameras), track=rows)
    out = solved(ctx.output("poses"), cameras)
    (out / "points3D.bin").write_bytes(struct.pack("<Q", 0))
    with pytest.raises(browser_track.UnsizedError):
        browser_track.place(ctx, StageOutcome())


def test_seed_poses_are_read_only_in_the_format_the_page_writes(tmp_path: Path) -> None:
    assert browser_track.seeds(tmp_path) == []
    body = {"format": browser_track.SEED_FORMAT, "axes": "opengl", "rows": live(walk(3))}
    (tmp_path / browser_track.SEED_FILE).write_text(json.dumps(body))
    assert len(browser_track.rows_of(browser_track.seeds(tmp_path))) == 3
    (tmp_path / browser_track.SEED_FILE).write_text(json.dumps({**body, "axes": "opencv"}))
    with pytest.raises(ValueError, match="OpenGL"):
        browser_track.seeds(tmp_path)
    assert browser_track.rows_of([{"t": 1}, {"t": 0, "c2w": [0.0] * 16}, None]) == []


def test_the_recipe_ends_in_photo_meshs_own_mesh_stage() -> None:
    mine = plan_recipe(load_recipe("browser-mesh")).stages
    assert [(s.id, s.impl.name) for s in mine] == [
        ("normalize", "browser_frames"),
        ("pose", "browser_poses"),
        ("mesh", "textured_mesh_lods"),
    ]
    # A partly solved video fails with the count instead of publishing a fragment.
    assert mine[1].params["fail_below_registered_fraction"] == 0.7
