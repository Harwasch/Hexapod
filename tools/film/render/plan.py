"""Pure logic for the film render: frame planning, resume, cost forecast and the budget gate.

No Modal and no Blender here, so every rule that spends or saves money is unit-tested
(tests/test_plan.py). The CLI (cli.py) feeds it the timeline, the volume listing, Modal's
published rates and `modal billing report`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from settings import CROPS

# Spend for this film counts every Modal app whose name starts with this prefix.
APP_PREFIX = "hex-film-render"
DEFAULT_CAP_USD = (
    5.0  # Harrison's approval of 2026-12-10: smoke, bench and look stills only.
)
FILM_CAP_USD = 40.0  # The whole film (README, Budget); needs its own approval.
MAX_GPUS = 8
MIN_TIMEOUT_S = 600
# Modal's GPU names (`gpu=`) and the matching key in `modal billing rates --json`.
GPU_RATE_KEYS = {
    "L4": "gpu_hour_cost_l4",
    "A10G": "gpu_hour_cost_a10g",
    "L40S": "gpu_hour_cost_l40s",
    "A100-40GB": "gpu_hour_cost_a100_40gb",
    "A100-80GB": "gpu_hour_cost_a100_80gb",
}


class BudgetError(RuntimeError):
    """A launch whose forecast plus spend to date would pass the cap."""


@dataclass(frozen=True)
class Chapter:
    name: str
    start: int  # global frame of the chapter's first frame
    frames: int
    hold: bool
    source: int | None = None  # a hold of another chapter's frame: not rendered again


@dataclass(frozen=True)
class FrameJob:
    crop: str
    chapter: str
    local: int  # frame within the chapter: the file name
    frame: int  # global (Blender) frame: chapters[c].start + local

    @property
    def key(self) -> str:
        return f"{self.crop}/{self.chapter}/{self.local:04d}.png"


def _length(spec: dict[str, Any]) -> int:
    for key in ("frames", "length", "count", "frame_count"):
        if key in spec:
            return int(spec[key])
    if "end" in spec:  # exclusive end, like a Python range
        return int(spec["end"]) - int(spec["start"])
    raise ValueError(f"chapter {spec!r} has no length (frames, length, count or end)")


def load_chapters(timeline: dict[str, Any]) -> list[Chapter]:
    """Read the chapters from timeline.json: a list of objects, or an object keyed by name."""
    raw = timeline["chapters"]
    items = (
        [{"name": k, **v} for k, v in raw.items()]
        if isinstance(raw, dict)
        else list(raw)
    )
    chapters = []
    for spec in items:
        name = spec.get("name") or spec.get("id")
        if not name:
            raise ValueError(f"chapter {spec!r} has no name or id")
        n = _length(spec)
        if n < 1:
            raise ValueError(f"chapter {name} has {n} frames")
        hold = bool(spec.get("hold", False))
        source = spec.get("source")
        chapters.append(
            Chapter(
                str(name),
                int(spec["start"]),
                n,
                hold,
                None if source is None else int(source),
            )
        )
    return chapters


def plan_frames(
    chapters: list[Chapter],
    crops: tuple[str, ...] = ("wide", "tall"),
    only: set[str] | None = None,
) -> list[FrameJob]:
    """Every frame to render, in film order per crop.

    A hold renders once (the player repeats it); a hold with a `source` frame reuses that frame
    from another chapter and renders nothing.
    """
    for crop in crops:
        if crop not in CROPS:
            raise ValueError(f"unknown crop {crop!r}; expected one of {sorted(CROPS)}")
    if only is not None:
        unknown = only - {c.name for c in chapters}
        if unknown:
            raise ValueError(f"unknown chapters {sorted(unknown)}")
    jobs = []
    for crop in crops:
        for ch in chapters:
            if (only is not None and ch.name not in only) or ch.source is not None:
                continue
            for local in range(1 if ch.hold else ch.frames):
                jobs.append(FrameJob(crop, ch.name, local, ch.start + local))
    return jobs


def pending(jobs: list[FrameJob], existing: set[str]) -> list[FrameJob]:
    """Resume: drop the frames whose 8-bit PNG (written last, so the checkpoint) already exists."""
    return [j for j in jobs if j.key not in existing]


def parse_pairs(
    pairs: list[str], crops: tuple[str, ...] | None = None
) -> list[tuple[str, int]]:
    """`wide:120 tall:300` -> [("wide", 120), ("tall", 300)].

    `crops` are the crops the scene renders (settings.SCENES); the film's by default.
    """
    allowed = tuple(CROPS) if crops is None else crops
    out = []
    for p in pairs:
        crop, sep, frame = p.partition(":")
        if not sep or crop not in allowed or not frame.lstrip("-").isdigit():
            raise ValueError(
                f"bad still {p!r}; write crop:frame with a crop of {list(allowed)}, "
                f"e.g. {allowed[0]}:120"
            )
        out.append((crop, int(frame)))
    return out


def hourly_usd(rates: dict[str, Any], gpu: str, cpu: float, mem_gib: float) -> float:
    """One container's price per hour from Modal's published rates: GPU + CPU cores + memory."""
    if gpu not in GPU_RATE_KEYS:
        raise ValueError(
            f"unknown GPU {gpu!r}; expected one of {sorted(GPU_RATE_KEYS)}"
        )
    return (
        float(rates[GPU_RATE_KEYS[gpu]])
        + cpu * float(rates["cpu_hour_cost"])
        + mem_gib * float(rates["mem_gib_hour_cost"])
    )


def forecast_usd(n_frames: int, s_per_frame: float, usd_per_hour: float) -> float:
    """Measured seconds per frame x frames x price."""
    return n_frames * s_per_frame * usd_per_hour / 3600.0


def task_timeout_s(s_per_frame: float | None, default_s: int = 1800) -> int:
    """At least twice the forecast per frame; the default stands in until a frame is measured."""
    if s_per_frame is None:
        return default_s
    return max(MIN_TIMEOUT_S, math.ceil(2 * s_per_frame))


def gate(forecast: float, spent: float, cap: float, allow_over: bool = False) -> None:
    """Refuse a launch whose forecast plus spend to date passes the cap, unless allowed over."""
    if forecast < 0 or spent < 0:
        raise ValueError("forecast and spend must be non-negative")
    if forecast + spent > cap and not allow_over:
        raise BudgetError(
            f"refused: forecast ${forecast:.2f} + spent ${spent:.2f} = ${forecast + spent:.2f} "
            f"is over the ${cap:.2f} cap (--allow-over only after Harrison approves)"
        )


def billed_by_app(
    rows: list[dict[str, Any]], prefix: str = APP_PREFIX
) -> dict[str, float]:
    """Sum `modal billing report --json` rows per app id, for this film's apps only."""
    out: dict[str, float] = {}
    for row in rows:
        if str(row.get("description", "")).startswith(prefix):
            out[row["object_id"]] = out.get(row["object_id"], 0.0) + float(row["cost"])
    return out


def spend_to_date(
    billed: dict[str, float], ledger: list[dict[str, Any]], covered_until: datetime
) -> float:
    """Billed spend, plus the forecast for launches billing may not have caught up with.

    Billing lags a run by minutes, so a run still going or ended after `covered_until` counts at
    the larger of its billed cost and its launch forecast.
    """
    total = sum(billed.values())
    for run in ledger:
        app_id = run.get("app_id")
        ended = run.get("ended")
        if (
            ended is not None
            and datetime.fromisoformat(ended) <= covered_until
            and app_id in billed
        ):
            continue
        total += max(0.0, float(run["forecast_usd"]) - billed.get(app_id, 0.0))
    return total
