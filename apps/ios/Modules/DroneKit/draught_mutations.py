"""Run under the project compile wrapper from the repository root.

Each mutation must compile and fail an assertion in its named test.
Only an isolated copy is ever modified.
"""

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

PACKAGE = Path("apps/ios/Modules/DroneKit")
CASES = [
    ("DroneKit/Draught", "persistentResidual", "guard residual == 0", "guard residual >= 0"),
    ("DroneKit/Seams", "captureLagCarries", "captureLag = 0.085", "captureLag = 0.0"),
    ("DroneKit/FlightGuard", "reviewStraight", "max(0.1, yawRate)", "0.1"),
    ("DroneKit/FlightGuard", "cannotLaunchBetween", "launching || unit.x", "unit.x"),
    (
        "DroneKit/Drone",
        "noPassageWhen",
        "!simulated || wind > 0 || halfExtents == Self.neo2HalfExtents || rotorDrag != nil",
        "!simulated || rotorDrag != nil",
    ),
    (
        "Simulated/SimulatedDrone",
        "shelfAndCorners",
        "length > limit ? sum * (limit / length) : sum",
        "sum",
    ),
    (
        "DroneKit/Draught",
        "draughtMonitorDetects",
        "excess || hypot(inferred.x, inferred.z) > Draught.airSpeed",
        "excess",
    ),
    ("DroneKit/Draught", "draftChange", "let initial = drift + error", "let initial = error"),
    ("DroneKit/Draught", "draftChange", "let initial = drift + error", "let initial = drift"),
    ("DroneKit/Draught", "draftChange", "0.5 * push * reaction * reaction", "0.0"),
    ("DroneKit/Draught", "draftChange", "initial + push * reaction", "initial"),
    ("DroneKit/Draught", "draftChange", "brake - push", "brake"),
    ("DroneKit/Draught", "infiniteStop", "remaining > 0", "remaining != 0"),
    ("DroneKit/Draught", "draftChange", "let upper = 3.0", "let upper = 1.0"),
    ("DroneKit/Draught", "draftChange", "2 * airSpeed", "airSpeed"),
    ("DroneKit/Draught", "forceLaw", "k * (wind - speed)", "k * wind"),
    ("DroneKit/Draught", "pushAtEither", "exceeded || v.1 || c.1", "exceeded || c.1"),
    ("DroneKit/Draught", "pushAtEither", "exceeded || v.1 || c.1", "exceeded || v.1"),
    ("DroneKit/Draught", "sustainedPush", "sustained || acceleration", "acceleration"),
    ("DroneKit/Draught", "shorterSender", "let hold = 0.15", "let hold = 0.25"),
    ("DroneKit/Draught", "shorterSender", "hold + 0.10", "hold + 0.0"),
    ("DroneKit/Draught", "noPassageWhen", "sweep + SIMD3(1, 0, 1)", "sweep"),
    (
        "DroneKit/Draught",
        "explicitOpeningVeto",
        "halfExtents: held) { return true }",
        "halfExtents: held) { return false }",
    ),
    ("DroneKit/FlightGuard", "noPassageWhen", "canStopInAir(unit, distance, swept)", "true"),
    (
        "DroneKit/FlightGuard",
        "excessiveHover",
        "if flying && (push.exceeded",
        "if false && (push.exceeded",
    ),
    ("DroneKit/StationHold", "stationDisplacement", "2 * response", "response"),
    (
        "DroneKit/StationHold",
        "stationDisplacement",
        "Draught.upper * Draught.reversal",
        "Draught.upper * Draught.airSpeed",
    ),
    ("DroneKit/StationHold", "stationDisplacement", "Draught.reversal * delay", "Draught.airSpeed * delay"),
    ("DroneKit/StationHold", "stationDisplacement", "2 * restoration", "restoration"),
    ("DroneKit/StationHold", "stationDisplacement", "max(floor, residual)", "residual"),
    ("DroneKit/StationHold", "stationEvidence", "3 * pose.velocityError)", "0.0)"),
    ("DroneKit/StationHold", "stationEvidence", "if witnessed && now", "if false && now"),
    ("DroneKit/StationHold", "stationRetreatOn", "lo + distance)", "lo)"),
    ("DroneKit/FlightGuard", "stationRetreatOn", "hold.freshPair, !coarse", "!coarse"),
    ("DroneKit/FlightGuard", "stationTable", "let extra = extraHold(speed)", "let extra = 0.0"),
]

if os.environ.get("DRONE_HOLD_MUTATIONS") == "1":
    CASES = [case for case in CASES if case[1].startswith("station")]


def check(package: Path, name: str, mutated: bool) -> bool:
    result = subprocess.run(
        [
            "swift", "test", "--package-path", str(package), "--jobs", "2",
            "--disable-sandbox", "--no-parallel", "--scratch-path",
            str(Path.cwd() / ".swift-scratch/Mutations"), "--filter", name,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    log = result.stdout
    print(name, result.returncode, log.splitlines()[-1:] or "no output", flush=True)
    if mutated:
        passed = result.returncode == 1 and any(
            name in line and "recorded an issue" in line for line in log.splitlines()
        )
    else:
        passed = result.returncode == 0 and all(
            f"Test {case[1]}" in log for case in CASES
        )
    if not passed:
        print(log[-2500:], flush=True)
    return passed


def main() -> None:
    with tempfile.TemporaryDirectory(dir=os.environ["TMPDIR"]) as temp:
        copy = Path(temp) / "DroneKit"
        shutil.copytree(PACKAGE, copy, ignore=shutil.ignore_patterns(".build"))
        if not check(copy, "|".join(sorted({case[1] for case in CASES})), False):
            raise SystemExit("Baseline missing or failing")
        survivors = []
        for index, (file, name, old, new) in enumerate(CASES, start=1):
            source = copy / "Sources" / (file + ".swift")
            clean = source.read_text()
            if clean.count(old) != 1:
                raise SystemExit(f"Ambiguous mutation {index} in {file}")
            source.write_text(clean.replace(old, new))
            print(index, old, flush=True)
            if not check(copy, name, True):
                survivors.append(index)
            source.write_text(clean)
        if survivors:
            raise SystemExit(f"Surviving or invalid mutations {survivors}")
        print(f"All {len(CASES)} mutations detected")


if __name__ == "__main__":
    main()
