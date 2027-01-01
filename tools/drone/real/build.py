"""One fixed benchmark. Missing observations never count as calibrated."""

import csv
import itertools
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

if not sys.flags.isolated:
    raise SystemExit("use python -I")
sys.path.insert(0, str(Path(__file__).resolve().parent))
for var in ["OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"]:
    os.environ[var] = "1"
import cv2
import numpy as np

import aerial
import compose
import fetch
import score
import tum

OUT = Path.home() / ".cache/drone-scan/out/real"
MODES = list(itertools.product([False, True], [False, True], ["helpers", False, True]))


def dump(path, rows):
    if not rows:
        path.write_text("unavailable\n")
        return
    with path.open("w") as stream:
        w = csv.DictWriter(stream, rows[0].keys())
        w.writeheader()
        for row in rows:
            w.writerow(
                {
                    k: round(float(v), 7) if isinstance(v, (float, np.floating)) else v
                    for k, v in row.items()
                }
            )


def report(folder, rows):
    summary, details, models = [], [], []
    flights = [r for r in rows if r[0]["domain"] == "outdoor"]
    rows = [r for r in rows if r[0]["domain"] != "outdoor"]
    for row in flights:
        data = score.stats([row])
        data["verdict"] = (
            "POSE-PASS"
            if data["over_pct"] <= 0.3 and data["arrival_over_pct"] <= 0.3
            else "FAIL"
        )
        for k in (
            "wrong",
            "spin_wrong",
            "wrong_pct",
            "surface",
            "visible",
            "opened",
            "freed_pct",
            "far",
        ):
            data[k] = np.nan
        summary.append(
            {"mode": row[0]["mode"], "scope": "seq", "name": row[0]["seq"]} | data
        )
    dump(
        folder / "flight.csv", [r[0] | s for r, s in zip(flights, summary, strict=True)]
    )
    for mode in sorted({r[0]["mode"] for r in rows}):
        group = [r for r in rows if r[0]["mode"] == mode]
        for field in ["seq", "domain"]:
            for name in sorted({r[0][field] for r in group}):
                part = [r for r in group if r[0][field] == name]
                key = {"mode": mode, "scope": field, "name": name}
                summary.append(key | score.stats(part))
                details.extend(
                    key | item
                    for item in score.split(np.concatenate([r[2] for r in part]))
                )
        train, test = [
            np.concatenate([r[2] for r in group if (r[0]["seq"] in score.FIT) == fit])
            for fit in (True, False)
        ]
        models.extend({"mode": mode} | item for item in score.fit(train, test))
        key = {"mode": mode, "scope": "all", "name": "all"}
        summary.append(key | score.stats(group))
        details.extend(
            key | item for item in score.split(np.concatenate((train, test)))
        )
    summary.extend(
        {**r, "scope": "domain", "name": "outdoor"} for r in summary[: len(flights)]
    )
    dump(folder / "summary.csv", summary)
    dump(folder / "distances.csv", details)
    dump(folder / "fit.csv", models)
    dump(folder / "counts.csv", [r[0] for r in rows])
    return summary


def benchmark(pairs):
    cv2.setNumThreads(1)
    runs = {}
    for track, depth in pairs:
        exe = compose.build(track, depth)
        folder = OUT / (track[:9] + "-" + depth[:9])
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "refs.txt").write_text(track + "\n" + depth + "\n")
        runs[folder] = (exe, [])
    for seq in [*fetch.SIZES, aerial.Tower.seq]:
        print("Preparing", seq, file=sys.stderr, flush=True)
        fetch.space(0)
        if seq == aerial.Tower.seq:
            recording = aerial.Tower()
            refs = [(set(), set())] * 2
        else:
            recording = tum.Recording(seq)
            refs = [score.cells(recording, mono) for mono in (False, True)]
        for folder, (exe, rows) in runs.items():

            def replay(flags, exe=exe, recording=recording, refs=refs):
                out = score.run(exe, recording, *flags)
                return score.measure(recording, flags, refs[flags[1]], out)

            with ThreadPoolExecutor(max_workers=4) as pool:
                modes = [
                    m for m in MODES if recording.truth is not None or m[2] != "helpers"
                ]
                rows.extend(pool.map(replay, modes))
            if recording.truth is not None:
                dump(
                    folder / (seq + ".csv"),
                    [r[0] | score.stats([r]) for r in rows[-len(modes) :]],
                )
            print(
                folder.name,
                seq,
                "locks / scored depths",
                [(r[0]["locks"], len(r[2])) for r in rows[-len(modes) :]],
                file=sys.stderr,
                flush=True,
            )
        del replay, recording
    bad = False
    print(
        "refs                mode               sequence                       lock% over% arrival% worst  nDepth   1σ%   2σ% wrong/free open% gate"
    )
    for folder, (_, rows) in runs.items():
        for r in report(folder, rows):
            if r["scope"] != "seq":
                continue
            print(
                f"{folder.name} {r['mode']:<18} {r['name']:<30} {r['lock_pct']:5.1f}"
                f" {r['over_pct']:5.2f} {r['arrival_over_pct']:8.2f} {r['worst']:5.2f} {r['n']:7}"
                f" {r['one_pct']:5.1f} {r['two_pct']:5.1f} {r['wrong']:4}/{r['free']:<4}"
                f" {r['freed_pct']:5.1f} {r['verdict']}"
            )
            bad |= r["verdict"] not in ("PASS", "POSE-PASS")
    return int(bad)


if __name__ == "__main__":
    args = list(map(compose.resolve, sys.argv[1:]))
    if not args or len(args) % 2:
        raise SystemExit("expected pairs of tracker and distance refs")
    sys.exit(benchmark(list(zip(args[::2], args[1::2]))))
