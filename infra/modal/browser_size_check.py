"""How far off the finished model's size is with each live track, on poses a bench run kept.

    cd tools/pipeline && uv run python ../../infra/modal/browser_size_check.py \
        --run DIR --truth truth.json TRACK.json...

No GPU. Every track sizes the same solved cameras (`browser_mesh_bench.py --out DIR`), and
the phone's measured walk says how big they are.
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/pipeline"))

import browser_track  # noqa: E402
import sfm  # noqa: E402


def rows(path: Path) -> list[browser_track.Row]:
    values = json.loads(path.read_text())
    if isinstance(values, dict):
        values = [{"ms": float(ms), "c2w": c2w} for ms, c2w in values.items()]
    return browser_track.rows_of([{"t": v["ms"] / 1000, "c2w": v["c2w"]} for v in values])


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--truth", type=Path, required=True)
    parser.add_argument("tracks", type=Path, nargs="+")
    args = parser.parse_args()
    model = sfm.read_model(args.run / "poses")
    frames = json.loads((args.run / "frames_meta.json").read_text())["frames"]
    times = {f["name"]: float(f["offsetS"]) for f in frames}

    def size(live: list[browser_track.Row]) -> float | None:
        found = browser_track.fit(model, times, live)
        return None if found is None else found[0].scale

    true = size(rows(args.truth))
    if true is None:
        raise SystemExit("the solved cameras do not match the truth")
    for path in args.tracks:
        got = size(rows(path))
        off = "not usable" if got is None else f"{100 * (got / true - 1):+.1f}%"
        print(path.name, "size", off)  # noqa: T201


if __name__ == "__main__":
    main()
