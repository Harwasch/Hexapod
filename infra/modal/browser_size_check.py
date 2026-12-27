"""How well each way of reading size off a live track does, on poses a bench run kept.

    cd tools/pipeline && uv run python ../../infra/modal/browser_size_check.py \
        --run DIR --truth truth.json TRACK.json...

No GPU. Every way takes the same solved cameras (`browser_mesh_bench.py --out DIR`) and
prints how much too big the finished model would be, against the phone's measured walk.
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/pipeline"))

import browser_track  # noqa: E402
import numpy as np  # noqa: E402
import sfm  # noqa: E402


def rows(path: Path) -> list[browser_track.Row]:
    values = json.loads(path.read_text())
    if isinstance(values, dict):
        values = [{"ms": float(ms), "c2w": c2w} for ms, c2w in values.items()]
    return browser_track.rows_of([{"t": v["ms"] / 1000, "c2w": v["c2w"]} for v in values])


def sizes(solved: np.ndarray, live: np.ndarray, t: np.ndarray) -> dict[str, float]:
    """Metres per solved unit. `solved` is already turned into the live track's frame."""
    a, b = np.triu_indices(len(t), 1)
    x, y = solved[a] - solved[b], live[a] - live[b]
    gap, length = np.abs(t[a] - t[b]), np.linalg.norm(x, axis=1)
    out = {}
    far = length >= np.median(length)
    out["far"] = float((x[far] * y[far]).sum() / (x[far] ** 2).sum())
    for limit in (2.0, 4.0, 8.0):
        near = (gap <= limit) & (gap > 0.3) & (length > np.percentile(length, 5))
        dot, weight = (x[near] * y[near]).sum(axis=1), (x[near] ** 2).sum(axis=1)
        out[f"near{limit:g}_lsq"] = float(dot.sum() / weight.sum())
        ratio, order = dot / weight, np.argsort(dot / weight)
        half = np.searchsorted(np.cumsum(weight[order]), weight.sum() / 2)
        out[f"near{limit:g}_median"] = float(ratio[order][half])
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--truth", type=Path, required=True)
    parser.add_argument("tracks", type=Path, nargs="+")
    args = parser.parse_args()
    model = sfm.read_model(args.run / "poses")
    frames = json.loads((args.run / "frames_meta.json").read_text())["frames"]
    times = {f["name"]: float(f["offsetS"]) for f in frames}

    def against(live: list[browser_track.Row]) -> dict[str, float]:
        stamps = [r.t for r in live]
        pairs = [
            (i, r, times[i.name])
            for i in model.images
            if (r := browser_track.at(live, stamps, times[i.name])) is not None
        ]
        found = browser_track.fit(model, times, live)
        if found is None:
            return {}
        solved = np.array([i.centre for i, _, _ in pairs]) @ found[0].rotation.T
        centres = np.array([r.centre for _, r, _ in pairs])
        return sizes(solved, centres, np.array([t for _, _, t in pairs]))

    true = against(rows(args.truth))
    print("truth", {k: round(v, 4) for k, v in true.items()})  # noqa: T201
    for path in args.tracks:
        got = against(rows(path))
        off = {k: round(100 * (v / true["far"] - 1), 1) for k, v in got.items()}
        print(path.name, "too big by %:", off or "not usable")  # noqa: T201


if __name__ == "__main__":
    main()
