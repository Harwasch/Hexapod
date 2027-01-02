"""Home calibration sweep. Pixel error is the worst inverse projection at 480×270."""

import argparse
import json
import math
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import position_audit
from position_notice import WARNING

R = math.hypot(239.5, 134.5)
KINDS = ("focal", "centre", "distortion", "mix")


def parameters(kind, px):
    if kind not in KINDS or not 0 <= px <= 32:
        raise ValueError("Expected a bounded edge error")
    third = px / 3 if kind == "mix" else 0
    shift = px if kind == "centre" else third
    pull = px if kind == "distortion" else third
    zoom = (R - shift - pull) / (R - px) if kind in ("focal", "mix") else 1
    x = shift if kind == "centre" else shift * 239.5 / R
    y = 0 if kind == "centre" else shift * 134.5 / R
    k = pull / (R - pull) / (R / 264)**2
    return [zoom, x, y, k]


def next_errors(values):
    first = min((x for x, n in values.items() if n), default=None)
    if first is None:
        return [2 * max(values)] if max(values) < 32 else []
    low = max([0] + [x for x in values if x < first])
    return [(first + low) / 2] if first - low > .25 else []


def sweep(root, paths, build, budget):
    start = time.monotonic()
    if build:
        position_audit.build(root)
    rows = []
    values = {k: {} for k in KINDS}
    def run(case):
        kind, px = case
        tag = f"edge-{kind}-{px:g}"
        folder = root / ("home-" + tag)
        params = parameters(kind, px)
        if not folder.exists():
            position_audit.measure(root, paths, "home", tag, lens=params)
        if (folder / "exit").read_text() != "0":
            raise ValueError(f"NO RESULT {tag}")
        result = json.loads((folder / "result.json").read_text())
        if result["lens"] != params or result["all"]["n"] != 893:
            raise ValueError(f"Unexpected lens or delivery mask {tag}")
        frames = list(map(json.loads, (folder / "frames.jsonl").open()))
        locked = [r for r in frames if r["lock"]]
        past = [r for r in locked if r["error"] > r["bound"]]
        worst = max(locked, key=lambda r: r["error"] / r["bound"], default=None)
        return dict(warning=WARNING, kind=kind, px=px, locks=len(locked), over=len(past),
                    first=past[0]["n"] if past else None, worst=worst)

    # First check both sides of the bench boundary. Use the same unperturbed
    # control for all four searches. Include a three-pixel aligned stress too.
    work = [(k, x) for x in (.5, .99, 1, 2, 4, .25, .75) for k in KINDS]
    work.extend([("focal", 0), ("mix", 3)])
    with ThreadPoolExecutor(4) as pool:
        while work:
            if budget and time.monotonic() - start > budget - 90:
                print("Incomplete sweep. Resume without --build.")
                break
            group, work = work[:4], work[4:]
            for row in pool.map(run, group):
                rows.append(row)
                values[row["kind"]][row["px"]] = row["over"]
            (root / "edge.json").write_text(json.dumps(rows, indent=2))
            if not work:
                work = [(k, x) for k in KINDS for x in next_errors(values[k])]
    print(WARNING, values, flush=True)
    if work:
        raise SystemExit(2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("paths", type=Path)
    parser.add_argument("--build", action="store_true")
    parser.add_argument("--budget", type=int)
    args = parser.parse_args()
    sweep(args.out, args.paths, args.build, args.budget)
