"""Does each row of a scan's frame log belong to the movie frame at the same position?

Video frames are picked by position: row n is taken to be decoded frame n. The phone gives
both the same time, so the times in the movie say whether that is true. Without this check a
frame the encoder dropped would shift every later photo against its pose without a word."""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import imageio_ffmpeg
import numpy as np


def movie_times(movie: Path) -> list[float]:
    """When each frame is shown, in seconds and in order. Reads packets, decodes nothing."""
    listed = subprocess.run(  # noqa: S603
        [
            imageio_ffmpeg.get_ffmpeg_exe(),
            *("-nostdin", "-v", "error", "-copyts", "-i", str(movie)),
            *("-map", "0:v:0", "-c", "copy", "-copyts", "-f", "framecrc", "-"),
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=300,
    ).stdout.splitlines()
    base = next(line.split()[2] for line in listed if line.startswith("#tb 0:"))
    top, bottom = (int(part) for part in base.split("/"))
    rows = [line.split(",") for line in listed if line and not line.startswith("#")]
    return sorted(int(row[2]) * top / bottom for row in rows)


def pairing(times: Sequence[float], stamps: Sequence[float]) -> dict[str, Any]:
    """How far the frame at each row's position is from the row's own time.

    `wrong` counts the rows whose position holds a frame nearer to another row."""
    n = min(len(times), len(stamps))
    report: dict[str, Any] = {"movie": len(times), "log": len(stamps)}
    if n == 0:
        return {**report, "ok": False}
    shown, logged = np.asarray(times[:n]), np.asarray(stamps[:n])
    off = np.abs(shown - logged)
    gap = float(np.median(np.diff(np.asarray(stamps)))) if len(stamps) > 1 else 1 / 30
    wrong = off > gap / 2
    first = int(np.argmax(wrong)) if wrong.any() else None
    return {
        **report,
        "ok": len(times) == len(stamps) and first is None,
        "wrong": int(wrong.sum()),
        "firstWrong": first,
        "medianMs": round(float(np.median(off)) * 1000, 2),
        "worstMs": round(float(off.max()) * 1000, 2),
    }


def check(movie: Path, stamps: Sequence[float]) -> dict[str, Any]:
    """`pairing` of a recorded movie; what goes wrong here never stops a build."""
    try:
        return pairing(movie_times(movie), stamps)
    except Exception as error:
        return {"ok": None, "reason": f"{type(error).__name__}: {error}"[:300]}
