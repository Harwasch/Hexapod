"""CPU simulation only. Build once, then run individual battery jobs."""

import argparse
import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HARNESS = "1a3f8be62f84b2aed1e2a82bf231fe8dc1120672"
LEGACY = "b5b390a02eded773141c8434fdbacc0a0826164e"


def stage(work, simulator, compare):
    compare.prepare(work)
    compare.sources(work / "Sources", "DroneSimulated", simulator)
    # Use F's starting-room proposal with the same preview and confirmation.
    # Only clip the independent score. Record snapshots at F's own cadence.
    entry = work / "Sources/Compare/Loss.swift"
    import index

    index.index(entry.with_name("LegalViews.swift"))
    shutil.copy2(
        Path(__file__).with_name("SharpJudge.swift"),
        entry.with_name("SharpJudge.swift"),
    )
    source = entry.read_text()
    native = entry.with_name("ReachMask.swift").exists()
    prepare = "    try sharp.prepare(site.unoccupied, mask: ReachScore(site.unoccupied, mission: mission))"
    observe = "        surface?.observe(snapshot.state.truth)"
    if native:
        prepare = """    let roomFolder = URL(fileURLWithPath: directory, isDirectory: true)
    let roomCache = ProcessInfo.processInfo.environment["SORTIE_MASK_CACHE"].map { URL(fileURLWithPath: $0) }
    let roomMask = try ReachScore(site.unoccupied, mission: mission, beside: roomFolder, shared: roomCache)
    sharp.prepare(site.unoccupied, mask: roomMask)"""
        observe = "      surface?.observe(snapshot.state.truth)"
    changes = {
        "      item.row.fix = Fix(estimate, item.exposure, result.landmarks)": """      sharp.picture(item.exposure, frame:frame, n:item.row.n, flying:item.row.flight == .flying)
      item.row.fix = Fix(estimate, item.exposure, result.landmarks)""",
        "  private var surface: Surface?": "  private let sharp = SharpJudge()\n  private var surface: Surface?",
        # Use F's existing synchronous tick. Keep the async flight loop
        # identical to the previous room trial, including its raw score.
        "    let arriving = pending.first?.due == i ? pending.removeFirst() : nil": """    sharp.sample(state.truth, tick:i,
      scoring:direction != nil && state.flight == .flying && i % 5 == 0,
      original:surface,footprint:room)
    let arriving = pending.first?.due == i ? pending.removeFirst() : nil""",
        "      if let mapped {\n        #if SORTIE_CEILING": """      if let mapped {
        print("ROOM_DEPTH", i, mapped.time, mapped.metres.reduce(0) { $0 + ($1 > 0 ? 1 : 0) }, mapped.positionBound ?? -1)
        #if SORTIE_CEILING""",
        "let area = Area(site.lot)": "let area = Area(site.startingRoom)",
        "    room = RoomCoverage(plan, site: site, mission: mission)": """    room = RoomCoverage(plan, site: site, mission: mission)
"""
        + prepare
        + """
    if let z = site.world.doorway?.z, var clipped = surface {
      for key in clipped.buckets.keys { clipped.buckets[key]?.removeAll { $0.centre.z < z } }
      clipped.area = clipped.remaining.reduce(0) { $0 + $1.area }
      surface = clipped
    }""",
        observe: observe
        + '\n      print("ROOM_SCORE", i, surface?.coverage ?? 0, room?.score.close ?? 0)',
    }
    if native:
        # Keep the harness's own replay, pair blur and motion exports.
        changes["      let blur = PairBlur(motion.samples)"] = (
            "      sharp.reportFeed()\n      let blur = PairBlur(motion.samples)"
        )
    else:
        changes["    if let scoringMission {"] = "    if scoringMission != nil {"
        changes[
            "      let mask = try ReachScore(site.unoccupied, mission: scoringMission)"
        ] = """      sharp.reportFeed()
      guard let mask = sharp.frozen else { throw DroneFailure.refused("Missing reachable mask") }"""
    for old, new in changes.items():
        if source.count(old) != 1:
            raise ValueError(old)
        source = source.replace(old, new)
    if native:
        # The memory harness has its own synchronous equip, judge and finish.
        entry.write_text(source)
        return
    # Separate setup (including the large spin) from the async tick loop.
    # Swift 6.2 spilled beyond the combined suspension frame on this build.
    split = "    _ = await drone.connect()"
    if source.count(split) != 1:
        raise ValueError("unexpected flight loop")
    source = source.replace(
        split,
        """    try await fly(explorer)
  }

  @inline(never) private func fly(_ explorer: isolated DroneExplorer) async throws {
    _ = await drone.connect()""",
    )
    # Keep both the room geometry and the ground check synchronous.
    begin = source.index(
        "    let mission = try confirm()", source.index("  private func run(")
    )
    suspend = source.index("    if direction == nil { try await raw.begin(", begin)
    resume = source.index("    try explorer.begin(", suspend)
    end = source.index("    try await fly(explorer)", resume)
    source = (
        source[:begin]
        + "    let mission = try initialise(start)\n"
        + source[suspend:resume]
        + """    try publish(start, mission, explorer)
    try await fly(explorer)
  }

  @inline(never) private func initialise(_ start: Prepared) throws -> Mission {
"""
        + source[begin:suspend]
        + """    return mission
  }

  @inline(never) private func publish(_ start: Prepared, _ mission: Mission, _ explorer: isolated DroneExplorer) throws {
"""
        + source[resume:end]
        + source[end + len("    try await fly(explorer)\n") :]
    )
    entry.write_text(source)


def unpack(harness, revision):
    harness.mkdir(parents=True)
    sources = ["tools/drone/e2e", "tools/drone/sim/Sources/ScanSim"]
    sources += [
        f"apps/ios/Modules/{m}/Sources" for m in ["Capture", "DroneKit", "DroneMission"]
    ]
    with subprocess.Popen(
        [
            "git",
            "-C",
            Path(__file__).resolve().parents[5],
            "archive",
            revision,
            *sources,
        ],
        stdout=subprocess.PIPE,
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


def enter(harness):
    os.environ["GIT_DIR"] = subprocess.check_output(
        ["git", "rev-parse", "--absolute-git-dir"], text=True
    ).strip()
    os.chdir(harness)
    sys.path.insert(0, str(harness / "tools/drone/e2e"))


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
    parser.add_argument(
        "--version",
        choices=["before", "baseline", "after", "surface", "finish"],
        default="after",
    )
    parser.add_argument("--land-person", choices=["yes:4", "none"], default="yes:4")
    parser.add_argument("--hold-cm", choices=[0, 5, 10, 20], type=int)
    parser.add_argument("--explorer", default="HEAD")
    parser.add_argument("--harness", choices=[HARNESS, LEGACY], default=HARNESS)
    parser.add_argument("--seconds", type=int, default=120)
    parser.add_argument("--homes", type=int, nargs="+", default=[1, 7])
    parser.add_argument("--cloud", action="store_true")
    args = parser.parse_args()
    allowed = (
        set(range(1, 9))
        if args.cloud
        else ({1, 7} if args.step == "all" and args.version == "finish" else set())
    )
    if (
        args.step != "build"
        and not set(args.homes) <= allowed
        or len(set(args.homes)) != len(args.homes)
    ):
        parser.error("Use distinct allowed layouts")
    if not 1 <= args.seconds <= 750:
        parser.error("Duration out of range")
    root = args.root.resolve()
    harness = root / "harness"
    if args.step == "build":
        unpack(harness, args.harness)
    enter(harness)
    import batch
    import compare
    import wall_mode

    import corridor

    if args.step == "build":
        work = root / "build"
        a, c, g, s, land = map(
            compare.revision,
            ["de17454c9", "723170cf7", args.explorer, "f302b3e0a", "829b2b1cb"],
        )
        depth = compare.revision("b0046a143")
        corridor.install(compare, depth)
        stage(work, s, compare)
        binary = compare.build(work, c, g, root, a, ground=land)
        batch.check_frames(root, binary)
        shutil.copy2(binary, root / "pilot")
        refs = {
            "A": a,
            "C": c,
            "G": g,
            "S": s,
            "D": depth,
            "ground": land,
            "F": args.harness,
        }
        (root / "refs.json").write_text(json.dumps(refs, indent=2))
        return

    variant = args.version if args.land_person == "yes:4" else args.version + "-silent"
    if args.hold_cm is not None:
        variant += f"-{args.hold_cm}cm"
    os.environ.pop("DRONE_HOLD_CM", None)
    os.environ["DRONE_ROOM_BASELINE"] = str(int(args.version == "baseline"))
    if args.hold_cm is not None or args.version == "baseline":
        os.environ["DRONE_HOLD_CM"] = str(10 if args.hold_cm is None else args.hold_cm)
    out = root / variant / args.step
    out.mkdir(exist_ok=True, parents=True)
    if not (out / "pilot").exists():
        wall_mode.record(out, "own")
        for item in ["refs.json", "pilot", "frames.txt", "features"]:
            shutil.copy2(root / item, out / item)
    os.environ.pop("DRONE_ROOM_TOUR", None)
    if args.step != "off":
        os.environ["DRONE_ROOM_TOUR"] = {
            "before": "1",
            "surface": "3",
            "finish": "4",
        }.get(args.version, "2")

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
