"""Compare saved, simulated +X residual trials. Never infer a guard decision from the map."""

import argparse
import json
import math
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import position_notice
import batch
import sensitivity
import wall_mode

GUARDS = {"old": "1d917cd54", "new": "81e0b7f2a"}
TRACKERS = {"old": "165ab6ec4", "new": "ea9853aa5"}
SPEEDS = {30: [i / 100 for i in range(5, 46, 5)] + [.675], 110: [.1, .15, .2, .3, .45]}


def fly(root, guard, seconds):
    """One comparison group per queue job. Resolve the exact historical inputs first."""
    root = root.resolve()
    dest = root / guard
    os.environ["SORTIE_DRIFT_PROBE"] = "1"
    os.environ.setdefault("SORTIE_MASK_CACHE", str(root / ".reachable-v1"))
    refs = sensitivity.REFS | {"A": GUARDS[guard], "C": TRACKERS[guard]}
    batch.compile_pilot(dest, refs, None, "own")
    with ThreadPoolExecutor(4) as pool:
        for speed in SPEEDS[seconds]:
            jobs = []
            for arm, ceiling in sensitivity.ARMS.items():
                base = dest / str(seconds) / str(speed) / arm
                base.mkdir(parents=True, exist_ok=True)
                wall_mode.record(base, "own")
                for filename in ("pilot", "refs.json"):
                    link = base / filename
                    if not link.exists():
                        os.link(dest / filename, link)
                    elif not link.samefile(dest / filename):
                        raise ValueError(f"Mixed builds in {base}")
                inputs = base / "inputs.json"
                inputs.write_text(json.dumps({"wind": speed, "legacy_air": 1, "legacy_picture": 1}))
                for site in ("homes:1", "homes:4"):
                    job = pool.submit(batch.fly, base, site, seconds, scan_person="follow",
                                      land_person="none", ceiling=ceiling, inputs=inputs,
                                      timeout_seconds=100 if seconds == 30 else 200)
                    jobs.append((job, arm, site))
            for job, arm, site in jobs:
                measure(job.result(), arm, site, guard, seconds, speed)


def first_contact(ticks, contact, probe):
    hit = None
    for i, t in enumerate(ticks):
        if t["i"] != i:
            raise ValueError("Missing tick")
        audit = t.get("driftProbe")
        if probe and t["flight"] != "grounded" and not (audit and audit["reproduced"]):
            raise ValueError(f"Missing or inconsistent guard replay at tick {i}")
        # The historical pilot saved minimum clearance, not the swept contact latch.
        if (audit["contact"] if audit else t.get("minimum") == 0) and hit is None:
            hit = i
    if contact != (hit is not None):
        raise ValueError("Cannot time the recorded contact from the available ticks")
    return hit


def excursion(ticks, hit):
    """Downwind displacement before a negative X order, or peak up to first contact."""
    yaw = lag = rate = 0.0
    start = ticks[0]["truth"][0]
    peak = 0.0
    for t in ticks:
        if t["flight"] != "flying":
            continue
        s = t["sticks"]
        angle = t.get("driftProbe", {}).get("yaw", t.get("trueYaw", yaw))
        peak = max(peak, t["truth"][0] - start)
        if hit is not None and t["i"] >= hit:
            break
        if t["action"] != "none":
            continue
        if s["right"] * math.cos(angle) + s["forward"] * math.sin(angle) < 0:
            return peak, t["i"]
        # The original real-parts ticks omitted yaw. Same filters as ceilings.measure.
        for _ in range(5):
            lag += (s["turn"] - lag) * (.01 / .075)
            rate += (lag - rate) * (.01 / .12)
            yaw += rate * .01
    return peak, None


def measure(folder, arm, site, guard, seconds, speed):
    refs = json.loads((folder.parent / "refs.json").read_text())
    for k, prefix in (sensitivity.REFS | {"A": GUARDS[guard], "C": TRACKERS[guard]}).items():
        if not refs[k].startswith(prefix):
            raise ValueError(f"Wrong {k} at {folder}")
    outcome = json.loads((folder / "outcome.json").read_text())
    treatment = {"wind": speed}
    if "air" in outcome:
        if outcome["air"]["model"] != "legacy-flying-only":
            raise ValueError("Use air_trials.py for through-touchdown results")
        treatment["legacy_air"] = 1
        treatment["legacy_picture"] = 1
    row = sensitivity.observe(folder, site, arm, "wind", treatment)
    if (outcome["requestedSeconds"] != seconds or outcome["seed"] != int(site.split(":")[1])
            or outcome["readings"] != "realistic"):
        raise ValueError(f"Wrong battery at {folder}")
    for name, value in [("walls", "own"), ("thin", "dark"), ("scan-person", "follow"), ("land-person", "none")]:
        v = json.loads((folder / (name + ".json")).read_text())
        if (v.get("value") if isinstance(v, dict) else v) != value:
            raise ValueError(f"Unexpected {name} at {folder}")
    ticks = [json.loads(t) for t in (folder / "ticks.jsonl").read_text().splitlines()]
    hit = first_contact(ticks, row["contact"], guard == "new")
    drift, steer = excursion(ticks, hit)
    end = "land" if row["landed"] else "cut" if outcome["truncated"] else "no launch"
    result = dict(arm=arm, site=site, guard=guard, speed=speed, duration=seconds,
                  elapsed=row["seconds"], end=end, last=outcome["last"],
                  minimum=row["minimum"], hit=hit, time=None if hit is None else ticks[hit]["time"],
                  drift=drift, steer=steer, inventory=row["assumptions"]["sha256"])
    if hit is not None and guard == "new":
        # The pilot observes the result of the preceding command at the next tick.
        result["event"] = ticks[max(0, hit-1):hit+1]
    return result


def cell(r):
    when = "no" if r["hit"] is None else f"yes {r['time']:.2f}"
    gap = "—" if r["minimum"] is None else f"{r['minimum']:.3f}"
    order = "—" if r["steer"] is None else str(r["steer"])
    return [when, gap, f"{r['drift']:.3f} @ {order}", f"{r['end']} {r['elapsed']:.2f} {r['last']}"]


def compare(root):
    results = []
    lines = []
    for seconds, speeds in SPEEDS.items():
        lines += [f"### {seconds} s limit", "",
                  "| Home | Arm | m/s | 1d917cd54 hit s | Min m | Drift m @ tick | End s | 81e0b7f2a hit s | Min m | Drift m @ tick | End s |",
                  "|---|---|---:|---:|---:|---:|---|---:|---:|---:|---|"]
        for home in (1, 4):
            for arm in sensitivity.ARMS:
                for speed in speeds:
                    fields = [str(home), arm, str(speed)]
                    for guard in GUARDS:
                        folder = root / guard / str(seconds) / str(speed) / arm / f"homes-{home}"
                        row = measure(folder, arm, f"homes:{home}", guard, seconds, speed)
                        results.append(row)
                        fields.extend(cell(row))
                    lines.append("| " + " | ".join(fields) + " |")
        lines.append("")
    if len({r["inventory"] for r in results}) != 1:
        raise ValueError("Mixed inventories")
    (root / "comparison.json").write_text(json.dumps(position_notice.records(results), indent=2))
    (root / "comparison.md").write_text(position_notice.markdown("\n".join(lines)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--fly", choices=GUARDS)
    parser.add_argument("--seconds", type=int, choices=SPEEDS)
    args = parser.parse_args()
    if bool(args.fly) != bool(args.seconds):
        parser.error("--fly and --seconds must be supplied together")
    if args.fly:
        fly(args.root, args.fly, args.seconds)
    else:
        compare(args.root)
