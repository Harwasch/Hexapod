"""Acquisition at take-off. No simulated or real aircraft is commanded."""

import json
import math
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SITES = ("factory-centre", "factory", "ranch", "home")
SEEDS = range(2, 7)
SETUPS = ("box", "floor", "crouch", "both", "reference")
HEIGHTS = (0, 30, 60, 100, 130)


def fly(root, setup):
    if setup not in SETUPS:
        raise ValueError(setup)
    dest = root / setup
    dest.mkdir(exist_ok=True)
    cores = sorted(os.sched_getaffinity(0))[:4]

    def worker(j):
        core = cores[j]
        for site in SITES[j :: len(cores)]:
            for seed in SEEDS:
                trace = dest / f"{site}-{seed}.jsonl"
                if trace.exists():
                    continue
                with trace.with_suffix(".tmp").open("wb") as f:
                    subprocess.run(
                        [
                            "taskset",
                            "-c",
                            str(core),
                            root / "pilot",
                            "pads",
                            site,
                            str(seed),
                            setup,
                        ],
                        stdout=f,
                        check=True,
                    )
                trace.with_suffix(".tmp").replace(trace)
                print(setup, site, seed, flush=True)

    with ThreadPoolExecutor(len(cores)) as pool:
        list(pool.map(worker, range(len(cores))))
    (dest / "done").touch()


def valid(frame):
    if type(frame["lock"]) is not bool:
        raise ValueError("Missing lock state")
    if not frame["lock"]:
        return False
    if not (
        0 < frame.get("bound", 0) < math.inf and 0 <= frame.get("error", -1) < math.inf
    ):
        raise ValueError("Missing or invalid lock evidence")
    return frame["error"] <= frame["bound"]


def reliability(frames):
    # At 10 Hz six endpoints span half a second. Count only post-start
    # samples, and never mark the beginning of the spell as knowable then.
    run = 0
    for i, f in enumerate(frames):
        if f["i"] != 20 + i or not math.isfinite(f["height"]):
            raise ValueError("Non-contiguous climb")
        run = run + 1 if valid(f) else 0
        if run == 6:
            return (frames[i - 5]["height"], (i - 5) * 0.1, f["height"], i * 0.1)
    return None


def score(path):
    runs = [json.loads(line) for line in path.read_text().splitlines()]
    if [r["target"] for r in runs] != list(HEIGHTS):
        raise ValueError(f"Missing trial in {path}")
    first = runs[0]
    locks = []
    windows = []
    for r in runs:
        h = r["target"]
        frames = r["frames"]
        if (r["start"], r["initial"], r["spinSeconds"]) != (
            first["start"],
            first["initial"],
            first["spinSeconds"],
        ):
            raise ValueError("Mixed scans")
        if len(frames) != (40 + (h + 3) // 4 if h else 120):
            raise ValueError("Incomplete run")
        for i, f in enumerate(frames):
            if (
                f["i"] != i
                or abs(f["height"] - min((h or 144) / 100, max(0, i - 20) * 0.04))
                > 1e-7
                or not math.isfinite(f["height"])
            ):
                raise ValueError("Invalid sample")
            valid(f)
        prefix = 20 + (h + 3) // 4
        if frames[:prefix] != first["frames"][:prefix]:
            raise ValueError("Independent ascent did not replay")
        hold = frames[-20:] if h else frames[:20]
        locks.append(sum(f["lock"] for f in hold))
        windows.extend(hold)
    climb = first["frames"][20:]
    unique = windows + climb
    return {
        "path": str(path),
        "locks": locks,
        "initial": first["initial"],
        "start": first["start"],
        "seconds": first["spinSeconds"],
        "climb": sum(f["lock"] for f in climb),
        "reliable": reliability(climb),
        "bad": sum(f["lock"] and not valid(f) for f in unique),
        "first": sum(valid(f) for f in climb[:10]),
        "worst": max((f["error"] / f["bound"] for f in unique if f["lock"]), default=0),
    }


def describe(s):
    if not s["reliable"]:
        return ["—", "—", "—", "—", "—", "—"]
    h, t, k, u = s["reliable"]
    return [
        f"{100 * h:.0f}",
        f"{t:.1f}",
        f"{45 * t:.1f}",
        f"{100 * k:.0f}",
        f"{u:.1f}",
        f"{45 * u:.1f}",
    ]


def table(rows):
    return ["| " + " | ".join(map(str, row)) + " |" for row in rows]


def report(root):
    tracker = (root / "tracker").read_text().strip()
    totals = [
        [
            "Site",
            "Setup",
            "Start cm",
            "Spin s",
            "Ready /5",
            "Pad /100",
            "30 /100",
            "60 /100",
            "100 /100",
            "130 /100",
            "Climb /500",
            "≤1 s /5",
            "Any /5",
            "Past",
            "Worst ×",
        ],
        ["---", "---"] + ["---:"] * 13,
    ]
    detail = [
        [
            "Site",
            "Setup",
            "Seed",
            "Start cm",
            "Start check",
            "Pad /20",
            "First second /10",
            "Onset cm",
            "s",
            "Drift cm",
            "Confirmed cm",
            "s",
            "Drift cm",
            "Past",
        ],
        ["---", "---"] + ["---:"] * 12,
    ]
    results = {}
    for site in SITES:
        for setup in SETUPS:
            rows = [score(root / setup / f"{site}-{seed}.jsonl") for seed in SEEDS]
            results[f"{site}/{setup}"] = rows
            totals.append(
                [
                    site,
                    setup,
                    f"{rows[0]['initial'] * 100:.1f}",
                    f"{rows[0]['seconds']:.1f}",
                    sum(r["start"] == "Ready" for r in rows),
                    *(sum(r["locks"][i] for r in rows) for i in range(5)),
                    sum(r["climb"] for r in rows),
                    sum(
                        r["reliable"] is not None and r["reliable"][3] <= 1
                        for r in rows
                    ),
                    sum(r["reliable"] is not None for r in rows),
                    sum(r["bad"] for r in rows),
                    f"{max(r['worst'] for r in rows):.3f}",
                ]
            )
            for seed, r in zip(SEEDS, rows, strict=True):
                detail.append(
                    [
                        site,
                        setup,
                        f"[{seed}](pads/{setup}/{site}-{seed}.jsonl)",
                        f"{r['initial'] * 100:.1f}",
                        r["start"],
                        r["locks"][0],
                        r["first"],
                        *describe(r),
                        r["bad"],
                    ]
                )
    (root / "scores.json").write_text(json.dumps(results, indent=2, allow_nan=False))
    parts = [
        "# Simulated · factory pad · real DroneTracker",
        "",
        f"Tracker source tree {tracker}. Seeds 2–6. Factory is the aisle at (2, −5) m. The centre is (0, 0). Home 1 and the ranch are controls. Scripted camera motion only. No launch is authorized or attempted.",
        "",
        "## Locks",
        "",
        *table(totals),
        "",
        "Each lock column counts five independent seeds × 20 pictures at 10 Hz. Pad is stationary. Heights are centimetres above that start. Each arrival replays the same prefix from rest and holds the specified height for two seconds. The separate uninterrupted climb rises at 40 cm/s to 144 cm then holds through picture 119. Ready is the tracker’s spin check. A refusal is retained. Locked can include a position outside its bound. Past and worst include each pad, continuous climb and arrival hold once, omitting shared prefixes.",
        "",
        "## First reliable position",
        "",
        *table(detail),
        "",
        "First second counts in-bound locks at 0.0–0.9 s from lift. Six successive locked exposures inside their stated position bounds span 0.5 s. Onset is the first frame of the earliest such run. Confirmation uses its sixth frame. Both heights are relative to the start. Drift is a worst-direction displacement at 45 cm/s until the respective exposure, before any delivery or processing delay. A dash means no confirming spell in 10 s, so allow at least 4.5 m at that rate. The summary counts confirmations within one second and at any time. A confirmed spell can still be lost.",
        "",
        "## Conditions",
        "",
        "The baseline follows C’s SpinComparison kind 0. The reference uses the previous 6 cm camera height. Floor uses A’s 3.2 cm centre height including installation tolerance. Box adds 70 cm to floor on an opaque 80 cm square oak support. The phone looks down once at the raised support during its knee bend. Its knee bend stops 34 cm above the camera start. Crouch adds one 14.4 s turn after 1 s to lower the phone, at 22.5–27.5 cm above the centre floor beside the aircraft, beginning and ending facing forward. Both adds that turn beside the box.",
        "",
        "To isolate the view, this matches C’s direct-input model at bb4b29dc7, including seeded noise, 8 ms phone exposure, 13 ms readout, range dropout, spin drift and an 8 mm height bias. The optical centre coincides with the body centre. No radio or video codec, crosswind, real floor reflections or physical flight. Drift is a calculation, not injected motion. A spin check or a camera lock alone cannot establish safe take-off.",
        "",
    ]
    findings = root / "findings.md"
    if findings.exists():
        parts[2:2] = [findings.read_text().strip(), ""]
    (root.parent / "pads.md").write_text("\n".join(parts))


if __name__ == "__main__":
    root = Path(sys.argv[2])
    if sys.argv[1] == "fly":
        import time

        start = time.monotonic()
        for setup in SETUPS[SETUPS.index(sys.argv[3]) :]:
            before = time.monotonic()
            fly(root, setup)
            duration = time.monotonic() - before
            if time.monotonic() - start + max(60, 2 * duration) > 225:
                break
    elif sys.argv[1] == "report":
        report(root)
    else:
        raise ValueError("Unknown command")
