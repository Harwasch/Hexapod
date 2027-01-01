"""Route C edits share one scoring and publication path."""

import os
from collections.abc import Callable
from pathlib import Path

from agent.geometry import Frame

from .inputs import frames
from .model import Row
from .scores import distance, training_scores

Edit = Callable[[bytes, list[Frame]], tuple[bytes, Row]]


def edit(training: Path, source: Path, out: Path, entry: Row, options: Row, apply: Edit) -> Row:
    if os.environ.get("ROOM_ROUTE") != "C":
        raise ValueError("route C only")
    entry.update(output=str(out), before=None, after=None, **options)
    original = source.read_bytes()
    cameras = frames(training)
    metric = distance()
    before = training_scores(original, cameras, metric)
    entry.update(before=before, after=before)
    if out.suffix.lower() != ".glb":
        raise ValueError("output must be a new GLB")
    if out.exists() or out.is_symlink():
        raise FileExistsError("output already exists")
    data, report = apply(original, cameras)
    after = training_scores(data, cameras, metric) if data != original else before
    with out.open("xb") as target:
        target.write(data)
    entry.update(after=after, result=report)
    return {"output": str(out), **report}
