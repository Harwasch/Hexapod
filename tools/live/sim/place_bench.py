"""Measure a fixed worker solve in a fresh process per method, CPU only."""

import argparse
import json
import resource
import time

import cv2
import numpy as np

from register.automatic import Strategy, locate, reference
from register.retrieval import describe, shortlist
from register.solve import errors
from register.wall import renders
from register.xfeat import XFeat
from sim.placement import DATA, cases, final_cases, load


def run(mode: str, names: list[str]) -> None:
    cv2.setNumThreads(1)
    for name in names:
        frames, truth, samples = load(name)
        start = time.perf_counter()
        indices = (
            shortlist({i: describe(frame.rgb) for i, frame in enumerate(frames)}, samples[0])
            if mode != "base" and "a" in mode
            else np.linspace(0, len(frames) - 1, 12, dtype=int)
        )
        selected = [frames[i] for i in indices]
        model = XFeat(DATA) if "b" in mode and mode != "base" else None
        refs = [
            v
            for f in selected
            if (v := reference(f, learned=model, robust_depth=mode != "base" and "e" in mode))
        ]
        if "f" in mode:
            refs.extend(renders(selected))
        if model and len(mode) > 1:
            refs.extend(
                v for f in selected if (v := reference(f, fixed=False, robust_depth="e" in mode))
            )
        ready = time.perf_counter()
        strategy = Strategy(
            tapo=mode != "base", chance="c" in mode, pool="d" in mode, learned=model
        )
        result = locate(
            refs, samples[0], temporal=tuple(samples[1:]), check_patches=True, strategy=strategy
        )
        stop = time.perf_counter()
        cm = deg = None
        state = "lost"
        if result["registration"] == "registered":
            cm, deg = errors(np.asarray(result["pose"]), truth)
            state = "correct" if "!" not in name and cm <= 2 and deg <= 0.5 else "wrong"
        print(
            json.dumps(
                {
                    "mode": mode,
                    "case": name,
                    "state": state,
                    "reason": result["reason"],
                    "cm": cm,
                    "deg": deg,
                    "seconds": stop - start,
                    "solve": stop - ready,
                    "mib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024,
                }
            ),
            flush=True,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "mode", choices=("base", "m", "c", "a", "d", "b", "e", "f", "cadbef", "cade")
    )
    parser.add_argument("--final", action="store_true")
    parser.add_argument("cases", nargs="*")
    args = parser.parse_args()
    if args.final and args.cases:
        parser.error("Use the complete final split")
    run(args.mode, final_cases() if args.final else args.cases or cases())
