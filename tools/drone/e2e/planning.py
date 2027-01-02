"""Explorer response wall time and the virtual-time delivery schedule."""

import hashlib
import json
import math
import statistics
from pathlib import Path

import exits
from position_notice import NOTICE


def options(factor, replay, key, plant=None):
    if factor not in (0, 1, 2, 4) or (plant is not None and (factor or replay or plant <= 0)):
        raise ValueError("Invalid timing treatment")
    if replay is not None:
        path = (Path(replay) / key.replace(":", "-") / "planner.json").resolve()
        data = path.read_bytes()
        if json.loads(data)["factor"] != factor:
            raise ValueError("Replay requires the original factor")
        return dict(factor=factor, replay=str(path), sha256=hashlib.sha256(data).hexdigest())
    return dict(factor=factor, plant=plant) if factor or plant else None


def table(folders, root=None):
    lines = [NOTICE, "", "Planner wall time in ms. Phone factor is a guess. P99 uses nearest rank.", "",
             "| Flight | Answers | Median | P99 | Worst | Factor | Late | Superseded |",
             "|---|---:|---:|---:|---:|---:|---:|---:|"]
    pooled = []
    def row(name, events, factor):
        times = sorted(e["wallNS"] / 1e6 for e in events)
        if not times:
            return f"| {name} | 0 | — | — | — | {factor} | 0 | 0 |"
        late = sum(e["status"] == "timeout" for e in events)
        replaced = sum(e["status"] == "superseded" for e in events)
        return (f"| {name} | {len(times)} | {statistics.median(times):.3f} | "
                f"{times[math.ceil(.99 * len(times))-1]:.3f} | {times[-1]:.3f} | "
                f"{factor} | {late} | {replaced} |")
    for folder in folders:
        name = folder.relative_to(root) if root else folder.name
        path = folder / "planner.json"
        if exits.code(folder) != 0 or not path.is_file():
            lines.append(f"| {name} | NO RESULT | | | | | | |")
            continue
        data = json.loads(path.read_text())
        pooled.extend(data["events"])
        lines.append(row(name, data["events"], data["factor"]))
    lines.append(row("Overall", pooled, "—"))
    return "\n".join(lines)
