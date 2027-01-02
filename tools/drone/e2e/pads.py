"""Acquisition at take-off. No simulated or real aircraft is commanded."""

import json
import math
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import position_notice

SITES = ("factory-centre", "factory", "ranch", "home")
SEEDS = range(2, 7)
SETUPS = ("box", "floor", "crouch", "both", "reference")
HEIGHTS = (0, 30, 60, 100, 130)


def fly(root, setup):
    if setup not in (*SETUPS, "palm"):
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
    palm = path.parent.name == "palm"
    if palm and not all(r.get("readings") == "realistic" for r in runs):
        raise ValueError("Palm study requires realistic readings")
    locks = []
    windows = []
    blocked = []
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
                or abs(
                    f["height"]
                    - min((h or (130 if palm else 144)) / 100, max(0, i - 20) * 0.04)
                )
                > 1e-7
                or not math.isfinite(f["height"])
            ):
                raise ValueError("Invalid sample")
            valid(f)
        prefix = 20 + (h + 3) // 4
        if frames[:prefix] != first["frames"][:prefix]:
            raise ValueError("Independent ascent did not replay")
        hold = frames[-20:] if h else frames[:20]
        blocked.append(palm and not all(f["clear"] for f in frames))
        locks.append(None if blocked[-1] else sum(f["lock"] for f in hold))
        windows.extend(hold)
    climb = first["frames"][20:]
    if palm:
        blocked[0] = not all(f["clear"] for f in first["frames"][:20])
        locks[0] = None if blocked[0] else sum(f["lock"] for f in first["frames"][:20])
        climb = climb[
            : next((i for i, f in enumerate(climb) if not f["clear"]), len(climb))
        ]
        windows = [f for f in windows if f["clear"]]
    unique = windows + climb
    return {
        "path": str(path),
        "locks": locks,
        "initial": first["initial"],
        "start": first["start"],
        "seconds": first["spinSeconds"],
        "length": len(climb),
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
            results[f"{site}/{setup}"] = position_notice.records(rows)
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
        "To isolate the view, this matches C’s direct-input model at bb4b29dc7, including seeded noise, 8 ms phone exposure, 13 ms readout, range dropout, spin drift and the shared controller readings. The optical centre coincides with the body centre. No radio or video codec, crosswind, real floor reflections or physical flight. Drift is a calculation, not injected motion. A spin check or a camera lock alone cannot establish safe take-off.",
        "",
    ]
    findings = root / "findings.md"
    if findings.exists():
        parts[2:2] = [findings.read_text().strip(), ""]
    (root.parent / "pads.md").write_text(position_notice.markdown("\n".join(parts)))


def palm_report(root):
    totals = [
        [
            "Site",
            "Spin Ready /5",
            "Held",
            "30 cm",
            "60 cm",
            "100 cm",
            "130 cm",
            "Climb",
            "Reliable ≤1 s",
            "Past",
        ],
        ["---"] + ["---:"] * 9,
    ]
    rows = [
        [
            "Site",
            "Seed",
            "Start cm",
            "Spin",
            "Held /20",
            "Climb",
            "From cm",
            "s",
            "Drift cm",
            "Known cm",
            "s",
            "Drift cm",
            "Past",
            "Worst ×",
        ],
        ["---"] + ["---:"] * 13,
    ]
    for site in SITES:
        data = [score(root / "palm" / f"{site}-{seed}.jsonl") for seed in SEEDS]

        def locks(k, data=data):
            holds = [r["locks"][k] for r in data if r["locks"][k] is not None]
            return f"{sum(holds)}/{len(holds) * 20}"

        totals.append(
            [
                site,
                sum(r["start"] == "Ready" for r in data),
                *(locks(i) for i in range(5)),
                f"{sum(r['climb'] for r in data)}/{sum(r['length'] for r in data)}",
                sum(bool(r["reliable"] and r["reliable"][3] <= 1) for r in data),
                sum(r["bad"] for r in data),
            ]
        )
        for seed, r in zip(SEEDS, data, strict=True):
            rows.append(
                [
                    site,
                    seed,
                    f"{r['initial'] * 100:.1f}",
                    r["start"],
                    r["locks"][0],
                    f"{r['climb']}/{r['length']}",
                    *describe(r),
                    r["bad"],
                    f"{r['worst']:.3f}" if r["climb"] or any(r["locks"]) else "—",
                ]
            )
    report = [
        "# Simulated · real DroneTracker · palm start",
        "",
        (root / "commit").read_text().strip() + " · realistic controller readings",
        "",
        *table(totals),
        "",
        *table(rows),
        "",
        "Raw locks include misses. Past counts positions beyond the bound once per independent hold or ascent. Holds use 20 pictures each. A blocked hold and any ascent from first contact are excluded. Six consecutive in-bound positions at 10 Hz establish reliability. From is the first sample, Known the sixth. Heights above release, drift at 45 cm/s from release. No take-off decision.",
        "",
        "Assumed 16.5 s spin ending at the launch point, 2 s held at 110–140 cm, 0.4 m/s vertical ascent to 130 cm above release. Lateral sway 22 mm at 0.40 Hz plus 2 mm at 7.3 Hz, yaw ±0.029 rad and pitch tremor ±0.008 rad. Motion tapers in the last quarter second. Crouched torso, sleeve and palm are opaque boxes lowering in 0.6 s. No rotor interaction, link or codec. Optical centre at body centre. Synthetic handheld drift, range scatter, noise and rolling exposure. No real palm-launch validation.",
        "",
    ]
    (root.parent / "palm.md").write_text(position_notice.markdown("\n".join(report)))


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
    elif sys.argv[1] == "palm":
        fly(root, "palm")
        palm_report(root)
    elif sys.argv[1] == "report":
        report(root)
    else:
        raise ValueError("Unknown command")
