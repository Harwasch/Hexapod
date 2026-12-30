"""Which tool a running stage is in, for how long, and how far: read from the stage's log.

Every external tool a stage runs is logged as `$ <argv>` (`contracts.StageContext.run`) and
most print a counter: COLMAP `Processed file [12/108]`, OpenMVS `Estimated depth-maps 12
(11.11%, ...)`, ffmpeg `time=00:00:33` of its `Duration:`. A *phase* is one tool, or one
counter of it, or what the tool does after a counter filled up. `StageTrack` cuts a log
into phases as it grows and times them; the row carries the result under `metrics.phases`,
during the stage (what runs now) and after it (seconds per phase). A later build of the
same recipe reads those seconds back as its forecast (`app.services.build_estimate`), so a
changed recipe corrects its own forecast after one build.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

#: The step metric this is kept under.
PHASES = "phases"
#: Before the first tool: the queue, the container and its downloads.
START = "start"
#: A stage that opens more phases than this is not described any better by more of them.
MAX_PHASES = 60
#: The most of a log read at once; a longer gap is skipped over to its end.
MAX_READ = 4_000_000

#: Runs several times side by side in one log (tools/pipeline/surface_areas.py), so its counters
#: jump between the runs and say nothing: it is one phase, by the clock.
SIDE_BY_SIDE = "ReconstructMesh"
#: Counters only that tool prints: the log can reach the reader without the tool's own line.
ONLY_THERE = {"Points inserted", "Points weighted"}

_COUNT = re.compile(r"([A-Za-z][A-Za-z -]*?)\s*\[(\d+)/(\d+)\]")
_PERCENT = re.compile(r"([A-Za-z][A-Za-z -]*?) \d+ \((\d+(?:\.\d+)?)%")
_DURATION = re.compile(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)")
_TIME = re.compile(r"\btime=(\d+):(\d+):(\d+(?:\.\d+)?)")


def _clock(match: re.Match[str]) -> float:
    hours, minutes, seconds = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def tool_name(argv: str) -> str:
    """`colmap feature_extractor`, `TextureMesh`, `bake.py`, `ffmpeg`: never a path."""
    words = argv.split()
    if not words:
        return "tool"
    name = PurePosixPath(words[0]).name
    if name.startswith("ffmpeg"):
        return "ffmpeg"
    if name == "colmap" and len(words) > 1:
        return f"colmap {words[1]}"
    script = next((PurePosixPath(word).name for word in words[1:] if word.endswith(".py")), None)
    return script or name


@dataclass
class StageTrack:
    started: float
    name: str = START
    since: float = 0.0
    fraction: float | None = None
    spent: list[list[Any]] = field(default_factory=list)
    _tool: str = START
    _counter: str | None = None
    _duration: float = 0.0
    _seen: Counter[str] = field(default_factory=Counter)

    def __post_init__(self) -> None:
        self.since = self.since or self.started

    def _open(self, name: str, now: float) -> None:
        self.fraction = None
        if len(self.spent) >= MAX_PHASES:
            return
        self.spent.append([self.name, round(max(0.0, now - self.since), 1)])
        self._seen[name] += 1
        self.name = name if self._seen[name] == 1 else f"{name} #{self._seen[name]}"
        self.since = now

    def _count(self, counter: str, fraction: float, now: float) -> None:
        if counter in ONLY_THERE and self._tool != SIDE_BY_SIDE:
            self._tool, self._counter = SIDE_BY_SIDE, None
            self._open(SIDE_BY_SIDE, now)
        if self._tool == SIDE_BY_SIDE:
            return
        fraction = min(1.0, max(0.0, fraction))
        # The same counter from the start again is the tool's next pass.
        again = self.fraction is not None and fraction < self.fraction - 0.5
        if self._counter != counter or again:
            self._counter = counter
            self._open(f"{self._tool}: {counter}", now)
        if self.fraction is None or fraction > self.fraction:
            self.fraction = fraction
        if fraction >= 1:
            self._counter = None
            self._open(f"{self._tool}: after {counter}", now)

    def line(self, line: str, now: float) -> None:
        if line.startswith("$ "):
            tool = tool_name(line[2:])
            if tool == SIDE_BY_SIDE == self._tool:
                return
            self._tool, self._counter, self._duration = tool, None, 0.0
            self._open(self._tool, now)
        elif self._tool == "ffmpeg":
            if found := _DURATION.search(line):
                self._duration = _clock(found)
            elif self._duration and (found := _TIME.search(line)):
                self.fraction = max(self.fraction or 0.0, min(1.0, _clock(found) / self._duration))
        elif self._tool != START:
            if found := _COUNT.search(line):
                if int(found[3]):
                    self._count(found[1], int(found[2]) / int(found[3]), now)
            elif found := _PERCENT.search(line):
                self._count(found[1], float(found[2]) / 100, now)

    def running(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "since": round(self.since, 1),
            "fraction": None if self.fraction is None else round(self.fraction, 3),
            "spent": list(self.spent),
        }

    def finished(self, now: float) -> dict[str, Any]:
        last = [self.name, round(max(0.0, now - self.since), 1)]
        return {"spent": [*self.spent, last]}


@dataclass
class LogTrack:
    """A `StageTrack` fed from a log file as it grows."""

    track: StageTrack
    offset: int = 0
    _pending: bytes = b""

    def read(self, path: Path, now: float) -> None:
        try:
            with path.open("rb") as handle:
                size = handle.seek(0, 2)
                if size - self.offset > MAX_READ:
                    self.offset, self._pending = size - MAX_READ, b""
                handle.seek(self.offset)
                data = handle.read(MAX_READ)
        except OSError:
            return
        self.offset += len(data)
        *lines, self._pending = (self._pending + data).split(b"\n")
        for line in lines:
            self.track.line(line.decode("utf-8", errors="replace"), now)
