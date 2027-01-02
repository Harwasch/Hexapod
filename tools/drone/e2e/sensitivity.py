"""Simulated flights only. Change the aircraft and received evidence, never the guard."""

import argparse
import json
import os
import statistics
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import position_notice
import assumptions
import batch
import ceilings
import exits
import rescore
import wall_mode

REFS = dict(A="1d917cd54", C="165ab6ec4", G="f66b93ba7", S="f302b3e0a", ground="829b2b1cb")
SITES = [*(f"homes:{i}" for i in range(1, 9)), "factory:1", "factory:2", "ranch:1", "ranch:2"]
ARMS = {"real": None, "map,pose": "map,pose"}
PROOF = ("climb_draught", "reading_delay", "turn_dropout", "brake", "stick_tau", "wind")


def treatments(proof=False):
    rows = assumptions.inventory()
    worst = {k: r["worst"] for k, r in rows.items() if r["worse"] != "fixed"}
    single = {k: {k: v} for k, v in worst.items() if not proof or k in PROOF}
    return {
        "default": {},
        "legacy-picture": {"legacy_picture": 1},
        **single,
        "closed-room": {"wind": rows["closed_room"]["value"]},
        "all": worst,
        # Pinned guard assumes 1.2. Also test the later 0.9 stress reference.
        "brake-30": {"brake": 0.84},
        "stress-brake-30": {"brake": 0.63},
        # Isolate a transport delay that consumes the guard's entire
        # reaction allowance, then one that exceeds it by half.
        "delay-ref": {"command_delay": rows["transition_reaction"]["value"]},
        "delay+50": {"command_delay": round(1.5 * rows["transition_reaction"]["value"], 9)},
        "wind+50": {"wind": 0.675},
        **{f"wind-{n:02d}": {"wind": n / 100} for n in range(5, 45, 5)},
    }


def observe(folder, site, arm, case, overrides):
    exits.check(folder)
    if exits.code(folder) != 0:
        raise ValueError(f"Unverified exit in {folder}")
    out = rescore.load(folder, "outcome")
    label = ceilings.label(ARMS[arm]) if ARMS[arm] else None
    if out.get("ceiling") != label or out["assumptions"]["overrides"] != overrides:
        raise ValueError(f"Wrong treatment in {folder}")
    gaps, wrong, sure, refused = [], 0, 0, 0
    last = first_zero = None
    with (folder / "ticks.jsonl").open() as stream:
        for i, line in enumerate(stream):
            tick = json.loads(line)
            if tick["i"] != i or tick.get("ceiling") != label:
                raise ValueError(f"Mixed ticks in {folder}")
            last = tick["time"]
            # This running minimum also includes the final descent into landed.
            if (tick.get("minimum") is not None and out.get("launch") is not None
                    and last >= out["launch"]):
                gaps.append(tick["minimum"])
                if first_zero is None and tick["minimum"] == 0:
                    first_zero = last
            if tick["flight"] != "grounded" and tick["reason"] not in (
                "explorer", "grounded", "takingOff", "landed"
            ):
                refused += 1
            if tick.get("allowance") is not None and tick.get("error") is not None:
                sure += 1
                wrong += tick["error"] > tick["allowance"]
    if last is None or abs(last - out["time"]) > 1e-6:
        raise ValueError(f"Incomplete battery in {folder}")
    home = site.startswith("homes:")
    metrics = {}
    for metric in ("surface", "coarse", "close"):
        for scope in ("room", "home"):
            if home:
                score = out["reachable"][scope][metric]["score"]
            else:
                # Large sites construct Surface lazily on the first flying
                # tick. A refused takeoff has no exposures to credit.
                if scope == "room":
                    score = None
                elif metric == "surface" and out.get("launch") is None:
                    score = 0.0
                else:
                    score = out[metric]
            metrics[scope + "_" + metric] = score
    return dict(site=site, arm=arm, case=case, **metrics, refused=refused,
                wrong=wrong, sure=sure, contact=out["contact"], minimum=min(gaps, default=None),
                first_zero=first_zero, launched=out.get("launch") is not None, landed=out["landed"], seconds=last,
                assumptions=out["assumptions"], reachable=out.get("reachable"))


def aggregate(records):
    baseline = {(r["site"], r["arm"]): r for r in records if r["case"] == "default"}
    rows = []
    for arm, case in sorted({(r["arm"], r["case"]) for r in records}):
        group = [r for r in records if (r["arm"], r["case"]) == (arm, case)]
        if sorted(r["site"] for r in group) != sorted(s for s, a in baseline if a == arm):
            raise ValueError(f"Unmatched sites for {arm} {case}")
        def loss(r):
            k = "room_surface" if r["site"].startswith("homes:") else "home_surface"
            return baseline[r["site"], arm][k] - r[k]
        rows.append(dict(
            arm=arm, case=case, loss=statistics.mean(map(loss, group)),
            minimum=min((r["minimum"] for r in group if r["minimum"] is not None), default=None),
            **{k: sum(r[k] for r in group) for k in ("refused", "wrong", "sure", "contact", "launched")},
            flights=len(group),
        ))
    return sorted(rows, key=lambda r: (-r["loss"], r["arm"], r["case"]))


def wind_summary(records):
    tests = {}
    for r in records:
        delta = r["assumptions"]["overrides"]
        if r["launched"] and set(delta) == {"wind"}:
            tests.setdefault((r["site"], r["arm"]), []).append((delta["wind"], r["contact"]))
    result = []
    for (site, arm), samples in sorted(tests.items()):
        first = min((v for v, hit in samples if hit), default=None)
        lower = max((v for v, hit in samples if not hit and (first is None or v < first)), default=None)
        higher = sorted(v for v, hit in samples if not hit and first is not None and v > first)
        result.append(dict(site=site, arm=arm, first=first, lower=lower, higher_clear=higher))
    return result


def flight_label(r):
    end = "no launch" if not r["launched"] else "landed" if r["landed"] else "cutoff"
    return f"{r['case']} {r['arm']} {r['site']} ({r['seconds']:.2f} s, {end})"


def report(root, records):
    rows = aggregate(records)
    lines = [
        "# Simulated sensitivity", "",
        "Mean paired 3D loss in percentage points, one vote per site. Positive means worse.",
        "Homes use reachable-v1 start room. Factory and ranch use legacy site surfaces.",
        "Minimum hull clearance is in metres. Refusals count airborne control ticks.",
        "Wrong / sure counts fixes outside the stated position bound at exposure among locked fixes.",
        "No launch is retained as zero coverage. A missing distance is never evidence of clearance.",
        "Coverage from a contact flight is retained for diagnosis only.",
        "The map,pose arm uses truth for mapping and pose and retains the real guard.", "",
        "| Input | Arm | Loss pp | Min m | Refusals | Contacts | Wrong / sure | Launches |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for row in rows:
        gap = "—" if row["minimum"] is None else f"{row['minimum']:.3f}"
        lines.append(
            f"| {row['case']} | {row['arm']} | {100*row['loss']:+.3f} | {gap} | "
            f"{row['refused']} | {row['contact']} | {row['wrong']} / {row['sure']} | "
            f"{row['launched']} / {row['flights']} |"
        )
    winds = wind_summary(records)
    if winds:
        lines += ["", "## Sustained +X drift in m/s", "",
                  "Only launched wind-only trials. First means lowest tested with contact.",
                  "A higher value can change the flight or force an earlier landing.",
                  "No tested interval establishes a safe limit.", "",
                  "| Site | Arm | Highest lower value without contact | First contact | Higher values without contact |",
                  "|---|---|---:|---:|---|"]
        for w in winds:
            higher = ", ".join(map(str, w["higher_clear"])) or "—"
            lines.append(f"| {w['site']} | {w['arm']} | {w['lower'] or '—'} | {w['first'] or '—'} | {higher} |")
    lines += ["", "## Contacts at tested values", ""]
    for r in records:
        if r["contact"]:
            zero = r.get("first_zero")
            when = "" if zero is None else f", first zero clearance at {zero:.2f} s"
            changes = r["assumptions"]["overrides"]
            detail = ", ".join(f"{k}={v}" for k, v in changes.items()) if len(changes) <= 3 else "joint trial"
            lines.append(f"- {flight_label(r)} {detail}{when}")
    if not any(r["contact"] for r in records):
        lines.append("No contact in this sample. These runs cannot establish a safe hardware limit.")
    lines += ["", *rescore.table([
        (flight_label(r), r["reachable"])
        for r in records if r["reachable"]
    ])]
    other = [r for r in records if not r["reachable"]]
    if other:
        lines += ["## Legacy factory and ranch coverage", "",
                  "| Flight | Site 3D | Coarse | Close |", "|---|---:|---:|---:|"]
        for r in other:
            lines.append(f"| {flight_label(r)} | {r['home_surface']:.3%} | "
                         f"{r['home_coarse']:.3%} | {r['home_close']:.3%} |")
    (root / "sensitivity.json").write_text(json.dumps(dict(positionWarning=position_notice.WARNING, rows=rows, wind=winds, flights=records), indent=2))
    (root / "sensitivity.md").write_text(position_notice.markdown("\n".join(lines)) + "\n")


def run(root, seconds, jobs, proof):
    root = root.resolve()
    sites = ["homes:1", "homes:4"] if proof else SITES
    cases = treatments(proof)
    batch.compile_pilot(root, REFS, None, "own")
    os.environ.setdefault("SORTIE_MASK_CACHE", str(root / ".reachable-v1"))
    tasks = []
    with ThreadPoolExecutor(jobs) as pool:
        for case, overrides in cases.items():
            for arm, flag in ARMS.items():
                out = root / case / arm
                out.mkdir(parents=True, exist_ok=True)
                wall_mode.record(out, "own")
                for file in ("pilot", "refs.json"):
                    path = out / file
                    if not path.exists():
                        os.link(root / file, path)
                    elif not path.samefile(root / file):
                        raise ValueError(f"Different {file} at {out}")
                path = out / "inputs.json"
                if path.exists() and json.loads(path.read_text()) != overrides:
                    raise ValueError(f"Changed treatment at {out}")
                path.write_text(json.dumps(overrides, sort_keys=True))
                for site in sites:
                    task = pool.submit(batch.fly, out, site, seconds, scan_person="follow",
                                       land_person="none", ceiling=flag, inputs=path)
                    tasks.append((task, site, arm, case, overrides))
        records = []
        for task, site, arm, case, overrides in tasks:
            folder = task.result()
            if rescore.load(folder, "outcome")["requestedSeconds"] != seconds:
                raise ValueError(f"Different flight duration at {folder}")
            record = observe(folder, site, arm, case, overrides)
            if record["assumptions"]["sha256"] != assumptions.settings()["sha256"]:
                raise ValueError("Mixed inventories")
            records.append(record)
    report(root, records)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--proof", action="store_true", help="Shortlist on homes 1 and 4 only")
    parser.add_argument("--seconds", type=int, choices=range(1, 751), metavar="SECONDS")
    parser.add_argument("--jobs", type=int, choices=range(1, 5), default=4)
    args = parser.parse_args()
    run(args.out, args.seconds or (30 if args.proof else 750), args.jobs, args.proof)
