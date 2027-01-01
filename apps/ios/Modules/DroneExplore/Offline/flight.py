"""CPU simulation only. Build once, then run individual battery jobs."""

import argparse
import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HARNESS = "cc0af8577319eba74ec9faffaa9eb21bb0ee582b"


def stage(work, simulator, compare):
    compare.prepare(work)
    compare.sources(work / "Sources", "DroneSimulated", simulator)
    # Use F's starting-room proposal with the same preview and confirmation.
    # Only clip the independent score. Record snapshots at F's own cadence.
    entry = work / "Sources/Compare/Loss.swift"
    source = entry.read_text()
    changes = {
        "let area = Area(site.lot)": "let area = Area(site.startingRoom)",
        "    room = RoomCoverage(plan, site: site, mission: mission)": """    room = RoomCoverage(plan, site: site, mission: mission)
    if let z = site.world.doorway?.z, var clipped = surface {
      for key in clipped.buckets.keys { clipped.buckets[key]?.removeAll { $0.centre.z < z } }
      clipped.area = clipped.remaining.reduce(0) { $0 + $1.area }
      surface = clipped
    }""",
        "        surface?.observe(snapshot.state.truth)": """        surface?.observe(snapshot.state.truth)
        print("ROOM_SCORE", i, surface?.coverage ?? 0, room?.score.close ?? 0)""",
    }
    for old, new in changes.items():
        if source.count(old) != 1:
            raise ValueError(old)
        source = source.replace(old, new)
    entry.write_text(source)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("step", choices=["build", "off", "all", "map", "real"])
    parser.add_argument("--explorer", default="HEAD")
    parser.add_argument("--seconds", type=int, default=120)
    parser.add_argument("--homes", type=int, nargs="+", default=[1, 3])
    parser.add_argument("--cloud", action="store_true")
    args = parser.parse_args()
    allowed = set(range(1, 9)) if args.cloud else {1, 3}
    if not set(args.homes) <= allowed or len(set(args.homes)) != len(args.homes):
        parser.error("Use distinct allowed layouts")
    if not 1 <= args.seconds <= (750 if args.cloud else 120):
        parser.error("Duration out of range")
    root = args.root.resolve()
    harness = root / "harness"
    if args.step == "build":
        harness.mkdir(parents=True)
        sources = ["tools/drone/e2e", "tools/drone/sim/Sources/ScanSim"]
        sources += [
            f"apps/ios/Modules/{m}/Sources"
            for m in ["Capture", "DroneKit", "DroneMission"]
        ]
        with subprocess.Popen(
            ["git", "archive", HARNESS, *sources], stdout=subprocess.PIPE
        ) as proc:
            subprocess.run(["tar", "-x", "-C", harness], stdin=proc.stdout, check=True)
        if proc.returncode:
            raise RuntimeError("Incomplete harness archive")
    os.environ["GIT_DIR"] = subprocess.check_output(
        ["git", "rev-parse", "--absolute-git-dir"], text=True
    ).strip()
    sys.path.insert(0, str(harness / "tools/drone/e2e"))
    import batch
    import compare
    import wall_mode

    if args.step == "build":
        work = root / "build"
        a, c, g, s, land = map(
            compare.revision,
            ["1d917cd54", "165ab6ec4", args.explorer, "f302b3e0a", "829b2b1cb"],
        )
        stage(work, s, compare)
        binary = compare.build(work, c, g, root, a, ground=land)
        batch.check_frames(root, binary)
        shutil.copy2(binary, root / "pilot")
        refs = {"A": a, "C": c, "G": g, "S": s, "ground": land, "F": HARNESS}
        (root / "refs.json").write_text(json.dumps(refs, indent=2))
        return

    out = root / args.step
    out.mkdir(exist_ok=True)
    if not (out / "pilot").exists():
        wall_mode.record(out, "own")
        for item in ["refs.json", "pilot", "frames.txt", "features"]:
            shutil.copy2(root / item, out / item)
    os.environ.pop("DRONE_ROOM_TOUR", None)
    if args.step != "off":
        os.environ["DRONE_ROOM_TOUR"] = "1"

    def run(n):
        folder = batch.fly(
            out,
            f"homes:{n}",
            args.seconds,
            scan_person="follow",
            land_person="none",
            ceiling=args.step if args.step in ("map", "all") else None,
        )
        if (folder / "exit").read_text().split()[0] != "0":
            raise RuntimeError((folder / "worker.log").read_text()[-1700:])
        if (
            args.step != "off"
            and "ROOM_PLAN" not in (folder / "worker.log").read_text()
        ):
            raise RuntimeError(f"Room planner inactive on {n}")
        print((folder / "outcome.json").read_text(), flush=True)

    with ThreadPoolExecutor(max_workers=2) as workers:
        list(workers.map(run, args.homes))


if __name__ == "__main__":
    main()
