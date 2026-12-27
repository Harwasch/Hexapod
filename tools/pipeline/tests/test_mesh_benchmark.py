from pathlib import Path

import numpy as np
import pytest

import mesh_benchmark as bench


def test_same_lidar_holdouts_are_never_training_inputs() -> None:
    rows: list[bench.Row] = [{"depth": {} if i % 2 else None} for i in range(40)]
    train, held = bench.partition(rows)
    assert len(held) == 4 and all(i % 2 for i in held)
    assert not set(train) & set(held)
    assert sorted(train + held) == list(range(40))
    assert bench.partition(rows) == (train, held)
    with pytest.raises(ValueError):
        bench.partition([{"depth": None}] * 30)


def test_depth_uses_valid_confident_lidar_and_reports_coverage() -> None:
    error, coverage = bench.geometry(
        np.array([1.0, 2.0, 3.0, 0.0, 4.0]),
        np.array([1.25, 0.0, 2.75, 3.0, 10.0]),
        np.array([2, 2, 1, 2, 0]),
    )
    assert error == 0.25 and coverage == pytest.approx(2 / 3)
    with pytest.raises(ValueError):
        bench.geometry(np.ones(4), np.zeros(4), np.ones(4))


def test_report_joins_exact_app_cost_across_intervals(tmp_path: Path) -> None:
    path = tmp_path / "cost.csv"
    path.write_text("Object ID,Cost\nap-1,0.0300\nap-1,0.015\nap-12,4.00\n")
    row = {
        "level": "texture",
        "path": "incremental",
        "app": "ap-1",
        "psnr": 32.1,
        "lpips": 0.1,
        "mae": 0.004,
        "coverage": 0.8,
        "seconds": 90,
    }
    table = bench.table([row], path)
    assert "0.0450" in table and "1.50" in table and "32.1" in table
    assert "pending" in bench.table([{**row, "app": "ap-2"}], path)
    assert bench.TIMEOUT * 7 * bench.HOURLY / 3600 < 10


def test_focus_mask_uses_optical_z_and_pose() -> None:
    frame = {
        "intrinsics": [1, 0, 1.5, 0, 1, 0.5, 0, 0, 1],
        "transform": np.eye(4).ravel().tolist(),
        "imageWidth": 3,
        "imageHeight": 1,
    }
    mask = bench.region(frame, np.ones((1, 3)), {"center": [0, 0, -1], "radiusM": 0.1})
    assert mask.tolist() == [[False, True, False]]
