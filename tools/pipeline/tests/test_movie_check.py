"""Rows and movie frames are paired by position; their times must bear that out."""

from __future__ import annotations

import subprocess
from pathlib import Path

import imageio_ffmpeg
import pytest

import movie_check


def clip(path: Path, frames: int, drop: int | None = None) -> None:
    """A 30 fps movie; `drop` leaves that frame out and keeps the others' times."""
    keep = [] if drop is None else ["-vf", f"select=not(eq(n\\,{drop}))"]
    subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(),
            *("-v", "error", "-f", "lavfi", "-i", "testsrc=size=64x48:rate=30"),
            *keep,
            *("-t", str(frames / 30), "-fps_mode", "passthrough", "-c:v", "libx264"),
            *("-video_track_timescale", "90000", str(path)),
        ],
        check=True,
    )


@pytest.mark.parametrize("drop", [None, 10])
def test_a_dropped_movie_frame_is_seen(tmp_path: Path, drop: int | None) -> None:
    movie = tmp_path / "rgb.mov"
    clip(movie, 30, drop)
    report = movie_check.check(movie, [n / 30 for n in range(30)])
    assert report["log"] == 30
    if drop is None:
        assert report["ok"] is True
        assert report["worstMs"] < 1
    else:
        assert report["ok"] is False
        assert (report["movie"], report["firstWrong"], report["wrong"]) == (29, 10, 19)


def test_a_wrong_time_is_seen_with_equal_counts() -> None:
    stamps = [n / 30 for n in range(10)]
    times = [*stamps[:5], *stamps[6:], 10 / 30]
    assert movie_check.pairing(times, stamps)["firstWrong"] == 5


def test_a_movie_that_cannot_be_read_stops_nothing(tmp_path: Path) -> None:
    broken = tmp_path / "rgb.mov"
    broken.write_bytes(b"not a movie")
    report = movie_check.check(broken, [0.0])
    assert report["ok"] is None
    assert report["reason"]
