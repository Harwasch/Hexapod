"""Match full-rate recordings to the phone's local (not cellular) pose log.

A periodic stream alone cannot tell us *which* frame came first. Require
independently identified common frames spanning the clip, e.g. recorded
frame counters or explicitly matched pictures. Never guess from file order,
filesystem dates, arrival at the API, or the instant Record was requested.
"""

from bisect import bisect_left
from itertools import pairwise
from statistics import median
from typing import Annotated

from pydantic import Field

from app.schemas.base import CamelModel
from app.services.errors import InvalidInputError

Us = Annotated[int, Field(strict=True, ge=0, le=2**53 - 1)]
Index = Annotated[int, Field(strict=True, ge=0, lt=250_000)]
Times = Annotated[list[Us], Field(min_length=3, max_length=250_000)]


class Recording(CamelModel):
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    leg: int = Field(strict=True, ge=0, le=255)
    # Presentation order after decoding, and the phone's monotonic picture times.
    pts_us: Times
    log_us: Times
    # Independent correspondences (video index, log index), including both ends.
    anchors: list[tuple[Index, Index]] = Field(min_length=3, max_length=4096)


class Alignment(CamelModel):
    sha256: str
    offset_us: int
    worst_us: int
    log_indices: list[int]


def match(clip: Recording) -> Alignment:
    video, log = clip.pts_us, clip.log_us
    if any(b <= a for times in (video, log) for a, b in pairwise(times)):
        raise InvalidInputError("Unordered timestamps")
    intervals = [b - a for a, b in pairwise(video)]
    period = median(intervals)
    if not 1_000_000 / 240 <= period <= 1_000_000 / 5:
        raise InvalidInputError("Unsupported frame rate")
    previous = (-1, -1)
    offsets = []
    for v, p in clip.anchors:
        if v >= len(video) or p >= len(log) or v <= previous[0] or p <= previous[1]:
            raise InvalidInputError("Invalid sync frames")
        offsets.append(log[p] - video[v])
        previous = (v, p)
    if clip.anchors[0][0] != 0 or clip.anchors[-1][0] != len(video) - 1:
        raise InvalidInputError("Sync frames must span the recording")
    # A median can conceal drift at opposite ends even when the residuals
    # about that median both fit. A single offset must hold end to end.
    if max(offsets) - min(offsets) > period:
        raise InvalidInputError("Clock drift exceeds one frame")
    offset = round(median(offsets))
    worst = max(abs(d - offset) for d in offsets)
    indices: list[int] = []
    fixed = dict(clip.anchors)
    for i, t in enumerate(video):
        target = t + offset
        j = bisect_left(log, target)
        if i in fixed:
            j = fixed[i]
        elif j == len(log) or (j and target - log[j - 1] < log[j] - target):
            j -= 1
        elif j and target - log[j - 1] == log[j] - target:
            raise InvalidInputError("Ambiguous frame")
        if indices and j <= indices[-1]:
            raise InvalidInputError("Dropped or repeated frame")
        error = abs(log[j] - target)
        # Never give a missing frame's long interval as extra slack.
        if error > min(period, intervals[max(0, i - 1)], intervals[min(i, len(intervals) - 1)]):
            raise InvalidInputError("Clock mismatch exceeds one frame")
        worst = max(worst, error)
        indices.append(j)
    return Alignment(sha256=clip.sha256, offset_us=offset, worst_us=worst, log_indices=indices)
