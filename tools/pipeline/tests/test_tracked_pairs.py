"""Choosing which photos to match from the phone's own cameras."""

from __future__ import annotations

import sqlite3
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

import arkit_ingest
import sfm
import tree_frames
from conftest import FIXTURE_PLY
from tracked_pairs import NEIGHBOURS, OTHERS, shared_view, tracked_pairs


def camera(index: int, position: tuple[float, float, float], yaw_deg: float) -> dict[str, Any]:
    """A level ARKit camera (it looks along its own -z) turned left by `yaw_deg`."""
    c, s = np.cos(np.radians(yaw_deg)), np.sin(np.radians(yaw_deg))
    transform = np.eye(4)
    transform[:3, :3] = [[c, 0, s], [0, 1, 0], [-s, 0, c]]
    transform[:3, 3] = position
    return record(index, transform, [500, 0, 320, 0, 500, 240, 0, 0, 1], (640, 480))


def record(
    index: int, transform: np.ndarray, intrinsics: list[float], size: tuple[int, int]
) -> dict[str, Any]:
    return {
        "index": index,
        "timestamp": index / 30,
        "transform": transform.ravel().tolist(),
        "intrinsics": intrinsics,
        "imageWidth": size[0],
        "imageHeight": size[1],
        "trackingState": "normal",
    }


def test_photos_that_see_the_same_things_share_a_view() -> None:
    same, beside, behind = (0, 0, 0), (0.3, 0, 0), (0, 0, 0)
    shared = shared_view([camera(0, same, 0), camera(1, beside, 0), camera(2, behind, 180)])
    assert shared[0, 0] == pytest.approx(1.0)
    assert 0.4 < shared[0, 1] < 1.0
    assert shared[0, 2] == 0.0
    np.testing.assert_allclose(shared, shared.T)


def test_a_second_visit_is_matched_and_the_other_side_of_the_room_is_not() -> None:
    # Down one wall of a room looking at it, back along the opposite wall, then the first
    # wall again.
    there = [camera(i, (i * 0.3, 0, 0), 0) for i in range(20)]
    opposite = [camera(20 + i, ((19 - i) * 0.3, 0, 2), 180) for i in range(20)]
    again = [camera(40 + i, (i * 0.3, 0, 0.1), 0) for i in range(20)]
    pairs = tracked_pairs([*there, *opposite, *again])
    assert pairs == sorted(set(pairs))
    assert all(i < j for i, j in pairs)
    for i in range(20):
        assert any(j - 40 in range(i - 1, i + 2) for a, j in pairs if a == i)
    assert not [(i, j) for i, j in pairs if i < 14 and 20 <= j < 40]


def test_every_photo_is_matched_with_the_ones_around_it_and_not_with_everything() -> None:
    count = 200
    pairs = tracked_pairs([camera(i, (0, 0, 0), i * 9.0) for i in range(count)])
    assert {(i, i + n) for i in range(count - 5) for n in range(1, NEIGHBOURS + 1)} <= set(pairs)
    assert len(pairs) <= count * (NEIGHBOURS + OTHERS)


def context(tmp_path: Path, run: Any, **params: Any) -> Any:
    (tmp_path / "poses").mkdir(exist_ok=True)
    return SimpleNamespace(
        work_dir=tmp_path,
        input=lambda name: tmp_path / name,
        param=lambda name, default=None: params.get(name, default),
        run=run,
        log=lambda line: None,
    )


@pytest.mark.parametrize("first", ["accepted", "fallback", "error"])
def test_a_solve_that_does_not_hold_up_is_matched_the_long_way(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first: str
) -> None:
    ran: list[str] = []
    ctx = context(tmp_path, lambda argv: ran.append(argv[1]), pairs="tracked")
    monkeypatch.setattr(sfm, "colmap_exe", lambda: "colmap-stand-in")
    monkeypatch.setattr(arkit_ingest, "seed_model", lambda *_: None)
    answers = [first, "accepted"]

    def refined(*_: Any) -> tuple[Any, dict[str, Any]]:
        answer = answers.pop(0)
        if answer == "error":
            raise ValueError("no usable points")
        return "model", {"status": answer, "fallbackReason": "too far off"}

    monkeypatch.setattr(arkit_ingest, "_refined", refined)
    frames = [camera(i, (i * 0.1, 0, 0), 0) for i in range(12)]
    model, report = arkit_ingest._solve(ctx, frames, tmp_path / "poses", ".png")
    assert (str(model), report["status"]) == ("model", "accepted")
    again = [] if first == "accepted" else ["sequential_matcher"]
    assert ran == ["feature_extractor", "matches_importer", *again]


@pytest.mark.skipif(not sfm.colmap_available(), reason="colmap is not on this machine")
def test_colmap_matches_only_the_chosen_pairs_and_places_every_photo(tmp_path: Path) -> None:
    count = 24
    truth = tree_frames.render_orbit(FIXTURE_PLY, tmp_path / "frames", count=count)
    lens = truth.intrinsics
    size = (lens.width, lens.height)
    matrix = [lens.fx, 0, lens.cx, 0, lens.fy, lens.cy, 0, 0, 1]
    records = []
    for i, pose in enumerate(truth.poses):
        (tmp_path / "frames" / pose.name).rename(tmp_path / "frames" / f"frame_{i:08d}.jpg")
        transform = np.eye(4)
        transform[:3, :3] = (np.diag([1.0, -1.0, -1.0]) @ pose.rotation).T
        transform[:3, 3] = -pose.rotation.T @ pose.translation
        records.append(record(i, transform, matrix, size))

    def run(argv: list[str]) -> None:
        subprocess.run(argv, check=True, capture_output=True)

    ctx = context(tmp_path, run, pairs="tracked", arkit_refine=False)
    model, _ = arkit_ingest._solve(ctx, records, tmp_path / "poses", ".jpg")
    assert model.registered == count
    assert model.points3d > 100
    with sqlite3.connect(tmp_path / "arkit.db") as db:
        matched = db.execute("SELECT count(*) FROM two_view_geometries").fetchone()[0]
    assert matched == len(tracked_pairs(records))
