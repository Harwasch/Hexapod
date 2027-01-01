"""CPU simulation only. Build once, then run individual battery jobs."""

import argparse
import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HARNESS = "40ac3ce00ffba0a87001d19b9590fded92b5a544"


def stage(work, simulator, compare):
    compare.prepare(work)
    compare.sources(work / "Sources", "DroneSimulated", simulator)
    # Use F's starting-room proposal with the same preview and confirmation.
    # Only clip the independent score. Record snapshots at F's own cadence.
    entry = work / "Sources/Compare/Loss.swift"
    shutil.copy2(
        Path(__file__).with_name("SharpJudge.swift"),
        entry.with_name("SharpJudge.swift"),
    )
    source = entry.read_text()
    changes = {
        "  private var surface: Surface?": "  private let sharp = SharpJudge()\n  private var surface: Surface?",
        "      try direction?.checkpoint(i)": """      try direction?.checkpoint(i)
      sharp.sample(snapshot.state.truth, tick:i,
        scoring:direction != nil && snapshot.state.flight == .flying && i % 5 == 0,
        original:surface,footprint:room)""",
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
    # Keep SIMD values and large optional scores out of the Swift async
    # frame. Check the compiled binary with F's unmodified memory gate.
    for start, stop, method, call in [
        (
            "    if let z = site.world.doorway?.z, var clipped",
            "    if ceiling != nil {",
            "clipRoom()",
            "    clipRoom()",
        ),
        (
            "      sharp.sample(",
            "      let finished = airborne",
            "judge(_ i: Int)",
            "      judge(i)",
        ),
    ]:
        begin = source.index(start)
        end = source.index(stop, begin)
        helper = (
            "  @inline(never) private func "
            + method
            + " {\n"
            + source[begin:end]
            + "  }\n"
        )
        source = source[:begin] + call + "\n" + source[end:]
        where = source.index("  private var snapshot: Snapshot!")
        source = source[:where] + helper + source[where:]
    # The snapshot pointer also spilled beyond the end of run's async
    # frame on Swift 6.2. Isolate both actor hops in a small async call.
    step = "snapshot = await drone.stepSnapshot("
    if source.count(step) != 2:
        raise ValueError("unexpected simulation steps")
    source = source.replace(step, "await advance(explorer, ")
    where = source.index("  private var snapshot: Snapshot!")
    source = (
        source[:where]
        + """
  @inline(never) private func advance(_ explorer: isolated DroneExplorer, _ dt: Double) async {
    snapshot = await drone.stepSnapshot(dt)
  }
"""
        + source[where:]
    )
    entry.write_text(source)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument(
        "step",
        choices=[
            "build",
            "off",
            "all",
            "map",
            "distance",
            "pose",
            "mappose",
            "map,pose",
            "real",
        ],
    )
    parser.add_argument("--version", choices=["before", "after"], default="after")
    parser.add_argument("--land-person", choices=["yes:4", "none"], default="yes:4")
    parser.add_argument("--explorer", default="HEAD")
    parser.add_argument("--seconds", type=int, default=120)
    parser.add_argument("--homes", type=int, nargs="+", default=[1, 3])
    parser.add_argument("--cloud", action="store_true")
    args = parser.parse_args()
    allowed = set(range(1, 9)) if args.cloud else {1, 3}
    if not set(args.homes) <= allowed or len(set(args.homes)) != len(args.homes):
        parser.error("Use distinct allowed layouts")
    if not 1 <= args.seconds <= (750 if args.cloud else 180):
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
        # F's batch preflight accepts only silence in a ceiling arm.
        # Permit the specific comparison reply in this isolated launcher.
        # Swift's landing person still waits for an actual question.
        launcher = harness / "tools/drone/e2e/batch.py"
        rule = 'land_person not in ("none", None)'
        original = launcher.read_text()
        if original.count(rule) != 1:
            raise ValueError("unexpected ceiling policy")
        launcher.write_text(
            original.replace(rule, 'land_person not in ("none", None, "yes:4")')
        )
    os.environ["GIT_DIR"] = subprocess.check_output(
        ["git", "rev-parse", "--absolute-git-dir"], text=True
    ).strip()
    sys.path.insert(0, str(harness / "tools/drone/e2e"))
    import batch
    import compare
    import corridor
    import wall_mode

    if args.step == "build":
        work = root / "build"
        a, c, g, s, land = map(
            compare.revision,
            ["de17454c9", "723170cf7", args.explorer, "f302b3e0a", "829b2b1cb"],
        )
        corridor.install(compare)
        stage(work, s, compare)
        binary = compare.build(work, c, g, root, a, ground=land)
        batch.check_frames(root, binary)
        shutil.copy2(binary, root / "pilot")
        refs = {"A": a, "C": c, "G": g, "S": s, "ground": land, "F": HARNESS}
        (root / "refs.json").write_text(json.dumps(refs, indent=2))
        return

    variant = args.version if args.land_person == "yes:4" else args.version + "-silent"
    out = root / variant / args.step
    out.mkdir(exist_ok=True, parents=True)
    if not (out / "pilot").exists():
        wall_mode.record(out, "own")
        for item in ["refs.json", "pilot", "frames.txt", "features"]:
            shutil.copy2(root / item, out / item)
    os.environ.pop("DRONE_ROOM_TOUR", None)
    if args.step != "off":
        os.environ["DRONE_ROOM_TOUR"] = "1" if args.version == "before" else "2"

    def run(n):
        folder = batch.fly(
            out,
            f"homes:{n}",
            args.seconds,
            scan_person="follow",
            land_person=args.land_person,
            ceiling=None if args.step in ("real", "off") else args.step,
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
