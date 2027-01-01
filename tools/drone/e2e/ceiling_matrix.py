"""CPU cloud comparison. Compile once per explorer. All flights use the same scorers."""

import argparse
import json
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import batch
import ceilings
import exits
import wall_mode


def continue_tours(build, keys, pool):
    """Continue only an unfinished, safely returned route with forward progress."""
    prior = {key: (build / "tour" / key.replace(":", "-"), 0) for key in keys}
    number = 1
    failed = False
    while prior:
        number += 1
        out = build / f"tour-{number}"
        flights = {}
        for key, (folder, start) in prior.items():
            o = json.loads((folder / "outcome.json").read_text())
            if exits.invalid(folder):
                # The saved tour comes from the same failed process.
                print(ceilings.WARNING, key, exits.invalid(folder), flush=True)
                failed = True
                continue
            if o.get("tourEnd") != "battery return":
                continue
            if not (
                o["landed"]
                and not o["contact"]
                and o["remaining"] >= 20
                and o["landingError"] <= 1
                and o["tourVisited"] > start
            ):
                print(ceilings.WARNING, key, "cannot continue", folder, flush=True)
                failed = True
                continue
            if not flights:
                out.mkdir(exist_ok=True)
                wall_mode.record(out, "own")
                for name in ("pilot", "refs.json"):
                    if (out / name).exists() and (out / name).read_bytes() != (
                        build / name
                    ).read_bytes():
                        raise ValueError(f"Different {name} at {out}")
                    shutil.copy2(build / name, out / name)
            future = pool.submit(
                batch.fly,
                out,
                key,
                750,
                "realistic",
                scan_person="follow",
                land_person="none",
                ceiling="tour",
                tour_prefix=folder / "tour.json",
            )
            flights[key] = (future, o["tourVisited"])
        prior = {key: (job.result(), start) for key, (job, start) in flights.items()}
        if prior:
            failed |= ceilings.report(out, list(prior), "tour")
    return failed


def run(root, explorers, jobs, site):
    keys = [f"{site}:{i}" for i in range(1, 9)]
    incomplete = False
    for explorer in explorers:
        from compare import revision

        build = root / revision(explorer)[:9]
        refs = {
            "A": "1d917cd54",
            "C": "165ab6ec4",
            "G": explorer,
            "S": "f302b3e0a",
            "ground": "829b2b1cb",
        }
        batch.compile_pilot(build, refs, None, "own")
        with ThreadPoolExecutor(jobs) as pool:
            for arm in (None, *ceilings.ARMS):
                out = build / (arm or "base")
                out.mkdir(exist_ok=True)
                wall_mode.record(out, "own")
                for name in ("pilot", "refs.json"):
                    dest = out / name
                    if dest.exists():
                        if dest.read_bytes() != (build / name).read_bytes():
                            raise ValueError(f"Different {name} in {dest}")
                    else:
                        shutil.copy2(build / name, dest)
                futures = [
                    pool.submit(
                        batch.fly,
                        out,
                        key,
                        750,
                        "realistic",
                        scan_person="follow",
                        land_person="none",
                        ceiling=arm,
                    )
                    for key in keys
                ]
                for future in futures:
                    future.result()
                if any(
                    not (out / key.replace(":", "-") / "outcome.json").exists()
                    for key in keys
                ):
                    incomplete = True
                    print(ceilings.WARNING, "incomplete", out, flush=True)
                    continue
                incomplete |= ceilings.report(out, keys, arm)
                if arm == "tour":
                    incomplete |= continue_tours(build, keys, pool)
        rows = []
        for file in sorted(build.glob("*/ceiling-report.json")):
            rows.extend(json.loads(file.read_text()))
        (build / "matrix.json").write_text(json.dumps(rows, indent=2) + "\n")
    return incomplete


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument(
        "--explorer",
        action="append",
        help="Repeat for each explorer. Defaults to both pinned revisions.",
    )
    parser.add_argument("--jobs", type=int, choices=range(1, 5), default=4)
    parser.add_argument("--site", choices=("home", "homes"), default="home")
    args = parser.parse_args()
    raise SystemExit(
        run(
            args.out.resolve(),
            args.explorer or ["f66b93ba7", "02b5b025f"],
            args.jobs,
            args.site,
        )
    )
