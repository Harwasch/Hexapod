"""Build the same camera and guard with two selections of C and G sources."""

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from collections import Counter
from functools import cache
from pathlib import Path

import wall_mode
import truth
from evidence import EFFECTS, PASSAGES, controls, fmt, passage_stats, rows
from loss import LABELS, annotate, features, launch_report, loss_image, sampled
from refusals import compare_table
from refusals import report as refusal_report

HERE = Path(__file__).resolve().parent
MODULES = Path("apps/ios/Modules")
HARNESS = (
    "Loss",
    "Codec",
    "Ceiling",
    "Tour",
    "Guided",
    "LegalViews",
    "ReachMask",
    "ReachScore",
    "PairBlur",
    "LandingPerson",
    "ScanPerson",
    "PeopleAudit",
    "Journey",
    "Neighbour",
    "Owner",
    "Survey",
    "Satellite",
    "Refusal",
    "HoverAudit",
    "RouteTrace",
    "Metre",
    "Direction",
    "Handoff",
    "DoorWind",
    "Paths",
    "World",
    "Surface",
    "Stereo",
    "Optics",
    "Footprint",
    "RoomCoverage",
    "Reachability",
)


@cache
def revision(ref):
    return subprocess.check_output(
        ["git", "rev-parse", "--verify", "--end-of-options", ref + "^{commit}"],
        text=True,
    ).strip()


def sensor_file(source, destination):
    # Keep SwiftPM's incremental build valid across explorer trials.
    if not destination.exists() or destination.read_bytes() != source.read_bytes():
        shutil.copyfile(source, destination)


def sources(root, module, commit):
    # No checkout, no branch-supplied package manifest or build script.
    project = "DroneKit" if module == "DroneSimulated" else module
    target = "Simulated" if module == "DroneSimulated" else module
    tree = f"{commit}:{MODULES}/{project}/Sources"
    command = ["git", "archive", "--format=tar", tree]
    if project == "DroneKit":
        command.append(target)
    data = subprocess.check_output(command)
    names = set()
    changed = False
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        for item in archive:
            path = Path(item.name)
            if item.isdir():
                continue
            if (
                not item.isfile()
                or path.is_absolute()
                or ".." in path.parts
                or not path.parts
                or path.parts[0] not in (target, "CTracking")
            ):
                raise ValueError(f"Unexpected branch input {path}")
            if path.parts[0] != target and module != "DroneTrack":
                raise ValueError(f"Unexpected target {path}")
            if module == "DroneSimulated":
                path = Path(module, *path.parts[1:])
            dst = root / path
            names.add(dst)
            content = archive.extractfile(item).read()
            if not dst.exists() or dst.read_bytes() != content:
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(content)
                changed = True
    if module == "DroneSimulated" and commit == wall_mode.SIMULATOR:
        plans = Path(module, "HomePlans.swift")
        sensor_file(HERE / "benchmark" / plans.name, root / plans)
        names.add(root / plans)
    # Historical guard refs predate the simulator-only codec bridge. Keep
    # their actual Observations parser and all decision logic unchanged.
    if module == "DroneKit":
        bridge = Path("DroneKit/Neo2/SimulatedReceiver.swift")
        dst = root / bridge
        if dst not in names:
            dst.parent.mkdir(parents=True, exist_ok=True)
            sensor_file(MODULES / "DroneKit/Sources" / bridge, dst)
            names.add(dst)
    for target in [module, "CTracking"] if module == "DroneTrack" else [module]:
        if not any(p.is_relative_to(root / target) for p in names):
            raise ValueError(f"Missing target {target}")
        for existing in (root / target).rglob("*"):
            if existing.is_file() and existing not in names:
                existing.unlink()
                changed = True
    if changed and module == "DroneTrack":
        # Force a refresh even for changes only to internal C++ headers.
        for src in (root / "CTracking").rglob("*.cpp"):
            src.touch()


def prepare(work):
    root = work / "Sources"
    dst = root / "Compare"
    dst.mkdir(parents=True)
    shutil.copy(HERE / "benchmark/Package.swift", work)
    shutil.copy(HERE / "benchmark/Entry.swift", dst)
    for name in HARNESS:
        shutil.copy(HERE / f"Sources/Sortie/{name}.swift", dst)
    tests = work / "Tests/SimulatedHomes"
    tests.mkdir(parents=True)
    for name in ("CeilingTests", "GuidedTests", "HomePlanTests", "DoorWindTests"):
        shutil.copy(HERE / f"Tests/SortieTests/{name}.swift", tests)
    shutil.copytree(HERE / "Sources/COptics", root / "COptics")
    for package, sub, name in (
        ("Capture", "CZlib", "CZlib"),
        ("Capture", "Capture", "Capture"),
        ("DroneKit", "DroneKit", "DroneKit"),
        ("DroneKit", "Simulated", "DroneSimulated"),
        ("DroneMission", "DroneMission", "DroneMission"),
    ):
        shutil.copytree(MODULES / package / "Sources" / sub, root / name)


def feedback_flags(root):
    """Historical G had no feedback. Historical A had no local wind observation."""
    if (
        "public func observeGuard("
        not in (root / "DroneExplore/Explorer.swift").read_text()
    ):
        return ["-Xswiftc", "-DSORTIE_NO_FEEDBACK"]
    if (
        "public var windAllowance:"
        not in (root / "DroneKit/FlightGuard.swift").read_text()
    ):
        return ["-Xswiftc", "-DSORTIE_NO_WIND_READING"]
    return []


def aircraft(root):
    """Keep joined integrate/move verbatim. Only the harness supplies sensors."""
    sim = root / "DroneSimulated"
    source = MODULES / "DroneKit/Sources/Simulated"
    drone = sim / "SimulatedDrone.swift"
    original = drone.read_bytes()
    if b"readings.enqueue(" not in original:
        # Pin both sides of each reviewed pre-receiver join. The second
        # plant carries an optional post-controller residual in move().
        expected = {
            "d13c82744b98ec0371e07efb077f70d4e224114ea1159ff4caf981931332969e": "5ae2a9b72cea7de76027b20f99d7a7f8a761d5f1f5b0acdc97e9409d32d78a14",
            # The people plant removes limbs during wall wash, then sweeps
            # both bodies and restores the visible geometry before exposure.
            "54361cf4eb1317e1437687859e9d44b5cffca6f8a5ff2af558531b536ebc38e3": "4c5914bcbf3a4f9dcf7e8b11b933dcf12c49980eed6010210fb30abf536f6a8b",
            "007a3aef7f209e7cd9ec7371434d9a484b6f4d08db6f8aa14ae7bfa769893634": "532426e6b65d19d482195743346f4f03bbb0b0bb201b8559f99aba7c11eb70cf",
        }.get(hashlib.sha256(original).hexdigest())
        if expected is None:
            raise ValueError("Unknown pre-receiver aircraft")
        # Keep the reviewed receiver bridge pinned even as the native
        # simulator gains its own, independently selectable truth settings.
        current = subprocess.check_output(
            ["git", "show", f"9e85b3b3e:{source / drone.name}"]
        )
        start = b"  private func integrate("
        end = b"  private func deliver()"
        plant = original[original.index(start) : original.index(end)]
        joined = current[: current.index(start)] + plant + current[current.index(end) :]
        # Changes outside the receiver need review before comparing flights.
        if hashlib.sha256(joined).hexdigest() != expected:
            raise ValueError("Review changes to the joined aircraft delivery bridge")
        drone.write_bytes(joined)
    for name in ("Readings.swift", "Spin.swift", "Pasture.swift", "Trial.swift"):
        sensor_file(source / name, sim / name)
    bridge = Path("DroneKit/Neo2/SimulatedReceiver.swift")
    sensor_file(source.parent / bridge, root / bridge)


def climb_duration(root, guard):
    """Keep the paired simulator's stated climb time on the pinned older plant."""
    sim = root / "DroneSimulated"
    if not guard or not (sim / "HomePlans.swift").is_file():
        return
    kit = root / "DroneKit/Drone.swift"
    if not kit.exists() or "public var takeOffSeconds:" not in kit.read_text():
        return
    world = sim / "World.swift"
    current = world.read_text()
    if "takeOffSeconds:" in current:
        return
    paired = source(guard, "DroneKit/Sources/Simulated/World.swift").decode()
    old = "takeOffExcursion: 1.32)"
    new = "takeOffExcursion: 1.32, takeOffSeconds: 2.3)"
    if current.count(old) != 1 or new not in " ".join(paired.split()):
        raise ValueError("Review the selected guard's simulated take-off duration")
    world.write_text(current.replace(old, new))
    return 2.3


def check_walls(simulator, kind):
    if kind == "own" and b"public enum WallTextures:" not in source(
        simulator, "DroneKit/Sources/Simulated/World.swift"
    ):
        raise ValueError(
            "Use --simulator " + wall_mode.SIMULATOR[:9] + " for --walls own"
        )


def simulator_ref(guard, simulator):
    """Resolve the legacy pairing explicitly and report its actual physics."""
    tree = f"{MODULES}/DroneKit/Sources"
    world = subprocess.check_output(
        ["git", "show", f"{simulator}:{tree}/Simulated/World.swift"]
    )
    if (
        b"DroneProfile.neo2HalfExtents" in world
        and subprocess.run(
            ["git", "cat-file", "-e", f"{guard}:{tree}/DroneKit/Airframe.swift"],
            stderr=subprocess.DEVNULL,
            check=False,
        ).returncode
    ):
        joined = revision("70fe4e803")
        print(
            f"Guard lacks Airframe. Using joined physics {joined} in place of {simulator}",
            flush=True,
        )
        return joined
    return simulator


def source(commit, path):
    try:
        return subprocess.check_output(
            ["git", "show", f"{commit}:{MODULES}/{path}"], stderr=subprocess.PIPE
        )
    except subprocess.CalledProcessError as error:
        raise ValueError(f"Missing source {path} in {commit}") from error


def rotation_fields(root, tracker):
    """Bridge the reviewed 81e0b7f2a / ea9853aa5 interface in the temporary package."""
    if not tracker.startswith("ea9853aa5"):
        return
    path = root / "DroneKit/Seams.swift"
    old = path.read_bytes()
    if b"public var turnLimit" in old:
        return
    extended = source(tracker, "DroneKit/Sources/DroneKit/Seams.swift")
    # Nothing except the two data members and their doc comments may differ.
    stripped, count = re.subn(
        rb"(?m)(?:^  /// [^\n]*\n)+  public var turnLimit(?:: Double\?| = Double\.infinity)\n",
        b"", extended,
    )
    # Hold C fixed across the guard pair. The older data contract also
    # predates PlaceProof and the optional PoseEstimate.place field.
    if hashlib.sha256(old).hexdigest() == "12912edc823ea90f7fc369d2d2e5a873ca88d8e833a00fbad289498cfb5c491f":
        if hashlib.sha256(stripped).hexdigest() != "a1f03ca1bfecf8326efa4917a2d605366ab0460b6411ddc3af5a64b77031f29c":
            raise ValueError("Unreviewed place-proof interface")
    elif count != 2 or stripped != old:
        raise ValueError("Unreviewed guard/tracker rotation interface")
    path.write_bytes(extended)


def install_ground(root, revision):
    """Add the matcher, leaving C's tracking ABI and A's decision code intact."""
    dt = root / "DroneTrack"
    kit = root / "DroneKit"
    cpp = root / "CTracking"
    base = "DroneTrack/Sources/"
    check = source(revision, base + "DroneTrack/LandingCheck.swift")
    if b"func observe(" not in check or b"RegisteredGround" not in check:
        raise ValueError("Expected the registered, two-observation ground check")
    for name in (
        "LandingCheck",
        "LandingHistory",
        "LandingVisibility",
        "GroundReferences",
        "SpinPad",
    ):
        file = f"DroneTrack/{name}.swift"
        (root / file).write_bytes(source(revision, base + file))
    # Old trackers expose the same camera and uncertainty fields but lack
    # the predicate used by the picture check. Do not replace a newer one.
    if not any(
        "func preciseCameraLock(" in path.read_text() for path in dt.glob("*.swift")
    ):
        (dt / "Precision.swift").write_bytes(
            source(revision, base + "DroneTrack/Precision.swift")
        )
    bridge = "DroneKit/RegisteredLanding.swift"
    (kit / "RegisteredLanding.swift").write_bytes(
        source(revision, "DroneKit/Sources/" + bridge)
    )
    (cpp / "GroundRegistration.cpp").write_bytes(
        source(revision, base + "CTracking/GroundRegistration.cpp")
    )
    # Only DTGround and its function declaration cross this bridge. DTPrior
    # changes between C revisions, so never splice a complete foreign header.
    path = "CTracking/include/CTracking.h"
    header = (root / path).read_text()
    pattern = r"typedef struct \{[^{}]*\} DTGround;\s*DTGround dt_ground\([^;{}]*\);"
    match = re.search(pattern, source(revision, base + path).decode())
    if not match:
        raise ValueError("Missing registered ground ABI")
    if "DTGround dt_ground(" not in header:
        split = header.rindex("#ifdef __cplusplus")
        (root / path).write_text(header[:split] + match.group() + "\n" + header[split:])
    elif match.group() not in header:
        raise ValueError("Conflicting ground declarations")


def wire(root, ground):
    guard = (root / "DroneKit/FlightGuard.swift").read_text()
    explorer = (root / "DroneExplore/Explorer.swift").read_text()
    flags = []
    if (
        "public struct HomeRoute:" in guard
        and "var homeRoute: ExplorerHomeRoute?" in explorer
    ):
        flags.append("-DSORTIE_ROUTE")
    if ground:
        if not (
            "public enum PadPicture" in guard
            and "landingView: LandingView?" in guard
            and (root / "DroneKit/LandingView.swift").exists()
        ):
            raise ValueError(
                "Selected guard cannot require a registered landing picture"
            )
        try:
            install_ground(root, ground)
        except ValueError as error:
            raise ValueError(f"Invalid --ground ref. {error}") from error
        flags.append("-DSORTIE_GROUND")
    return [arg for flag in flags for arg in ("-Xswiftc", flag)]


def openings(root, explorer):
    # E ships matching guide and explorer APIs together. Never simulate
    # the detection or splice an E detector into an older G comparison.
    sources(root, "DroneMission", explorer)
    text = "\n".join(
        p.read_text()
        for module in ["DroneMission", "DroneExplore"]
        for p in (root / module).glob("*.swift")
    )
    if not all(
        name in text
        for name in [
            "OpeningSurvey",
            "answerOpening(",
            "refusedOpenings",
            "observeOpenings(",
        ]
    ):
        raise ValueError(
            "--owner needs an --explorer ref with E's OpeningSurvey, guide and refusal feedback"
        )
    return ["-Xswiftc", "-DSORTIE_OPENINGS"]


def build(
    work,
    tracker,
    explorer,
    output,
    guard=None,
    *,
    ground=None,
    owner=False,
    tests=False,
    observe=None,
):
    root = work / "Sources"
    if guard:
        sources(root, "DroneKit", guard)
    aircraft(root)
    truth.install(root)
    if duration := climb_duration(root, guard):
        (output / "climb-profile.txt").write_text(
            f"Simulated profile from {guard} · takeOffSeconds {duration}\n"
        )
    sources(root, "DroneTrack", tracker)
    rotation_fields(root, tracker)
    sources(root, "DroneExplore", explorer)
    if ground is None and (root / "DroneTrack/LandingHistory.swift").exists():
        ground = tracker
    flags = wire(root, ground)
    if "public struct PlaceProof:" in (root / "DroneKit/Seams.swift").read_text():
        flags.extend(["-Xswiftc", "-DSORTIE_PLACE_PROOF"])
    if "func beginDoorWind(" in (root / "DroneSimulated/SimulatedDrone.swift").read_text():
        flags.extend(["-Xswiftc", "-DSORTIE_DOOR_WIND"])
    if observe is not None:
        observe(root)
    if "var possibleObstacles:" in (root / "DroneKit/Seams.swift").read_text():
        flags.extend(["-Xswiftc", "-DSORTIE_OBSTACLE_WARNINGS"])
    # Join the harness adapter only to the disposable build. The original
    # module files and the app have no ceiling entry point.
    entry = root / "DroneExplore/Explorer.swift"
    if (
        "private var survey: Survey?" in entry.read_text()
        and (root / "Compare/Ceiling.swift").exists()
    ):
        with entry.open("a") as joined:
            joined.write("\n" + (HERE / "benchmark/CeilingMap.swift").read_text())
        flags.extend(["-Xswiftc", "-DSORTIE_CEILING"])
    drift = root / "DroneExplore/DriftControl.swift"
    if (
        (root / "Compare/Guided.swift").exists()
        and drift.exists()
        and "static func speed(" in drift.read_text()
        and "static func worldVelocity(" in drift.read_text()
        and "mutating func shape(" in drift.read_text()
        and (root / "DroneExplore/PositionLimits.swift").exists()
    ):
        flags.extend(["-Xswiftc", "-DSORTIE_GUIDED"])
    world = (root / "DroneSimulated/World.swift").read_text()
    if (root / "DroneSimulated/HomePlans.swift").exists():
        flags.extend(["-Xswiftc", "-DSORTIE_PLANS"])
    else:
        flags.extend(["-Xswiftc", "-DSORTIE_LEGACY_PLANT"])
    if (root / "DroneSimulated/People.swift").exists():
        flags.extend(["-Xswiftc", "-DSORTIE_PEOPLE"])
    if "public enum ThinObjects:" in world:
        flags.extend(["-Xswiftc", "-DSORTIE_THIN"])
    if "public enum WallTextures:" in world:
        flags.extend(["-Xswiftc", "-DSORTIE_WALLS"])
    if (root / "DroneSimulated/ResidualDraught.swift").exists():
        flags.extend(["-Xswiftc", "-DSORTIE_DRAUGHT"])
    if owner:
        flags += openings(root, explorer)
    with (output / "build.log").open("w") as log:
        try:
            subprocess.run(
                [
                    "swift",
                    "test" if tests else "build",
                    *(["--no-parallel"] if tests else []),
                    "--package-path",
                    work,
                    "--scratch-path",
                    work / "build",
                    "--disable-sandbox",
                    "--jobs",
                    "2",
                    "-c",
                    "release",
                    "-Xswiftc",
                    "-enable-testing",
                    *feedback_flags(root),
                    *flags,
                ],
                stdout=log,
                stderr=subprocess.STDOUT,
                check=True,
            )
            c = root / "CTracking"
            subprocess.run(
                [
                    "clang++",
                    "-std=c++17",
                    "-O3",
                    "-I",
                    c,
                    "-I",
                    c / "include",
                    HERE / "features.cpp",
                    "-o",
                    output / "features",
                ],
                stdout=log,
                stderr=subprocess.STDOUT,
                check=True,
            )
        except subprocess.CalledProcessError:
            print((output / "build.log").read_text()[-2500:], file=sys.stderr)
            raise
    return work / "build/release/Compare"


def measure(binary, output, site, seconds, without, mode, paired):
    visit = output / site
    visit.mkdir()
    env = dict(
        os.environ,
        SORTIE_SECONDS=str(seconds),
        SORTIE_WITHOUT=without,
        SORTIE_MODE=mode,
    )
    trace = visit / "trace.jsonl"
    with trace.open("w") as stream:
        subprocess.run(
            [binary, "loss", site, visit, sys.executable, HERE / "codec.py"],
            env=env,
            stdout=stream,
            check=True,
        )
    result = json.loads((visit / "outcome.json").read_text())
    data = rows(trace)
    if not data:
        raise ValueError("No exposures")
    if result.get("delivery") != mode:
        raise ValueError("Wrong handoff mode")
    if paired and site == "home" and not without:
        for off in ("none", *EFFECTS):
            with (visit / f"without-{off}.jsonl").open("w") as stream:
                subprocess.run(
                    [
                        binary,
                        "control",
                        site,
                        trace,
                        "" if off == "none" else off,
                        sys.executable,
                        HERE / "codec.py",
                    ],
                    env=env,
                    stdout=stream,
                    check=True,
                )
        controls(visit, data)
    annotate(
        data,
        features(output, visit / "raw.gray", len(data)),
        features(output, visit / "decoded.gray", len(data)),
    )
    refusal_report(visit, data, loss_image)
    with (output / (site + ".jsonl")).open("w") as stream:
        for item in data:
            print(json.dumps(item, allow_nan=False), file=stream)
    return data, result


def passage(binary, output, key, without):
    trace = output / f"{key}.jsonl"
    with trace.open("w") as stream:
        subprocess.run(
            [binary, "control", key, "-", without], stdout=stream, check=True
        )
    return passage_stats(rows(trace), key)


def summary(data, outcome):
    if outcome["tracker"] != "DroneTracker":
        raise ValueError("Stand-in tracker")
    counts = Counter(r["cause"] for r in data)
    reasons = Counter(r["reason"] for r in data if r["cause"] == "guard")
    locks = [r["fix"] for r in data if r.get("fix", {}).get("lock")]
    label = (
        "window ended"
        if outcome["truncated"]
        else "landed"
        if outcome["landed"]
        else "no launch"
    )

    def metric(n):
        return fmt(n, len(data))

    return {
        "Exposures": str(len(data)),
        **{
            name: metric(counts[k]) if sampled(k, data, "cause") else "—"
            for k, name in LABELS.items()
        },
        "Guard · other details": ", ".join(f"{r} {n}" for r, n in reasons.items())
        or "—",
        "Launch checks": launch_report(data),
        "Chain lock": metric(len(locks)),
        "Raw lock": metric(sum(r["direct"]["lock"] for r in data)),
        **{
            f"Raw · {LABELS[key]}": metric(sum(r["directCause"] == key for r in data))
            for key in ("features", "rotation", "texture", "unknown")
        },
        "Beyond bound": str(sum(f["error"] > f["bound"] for f in locks)),
        "Max error / bound": f"{max(f['error'] / f['bound'] for f in locks):.3f}"
        if locks
        else "—",
        "Contact": str(outcome["contact"]),
        "Launch": f"{outcome['launch']:.2f} s"
        if outcome.get("launch") is not None
        else "—",
        "End": label,
        "Real tracker coarse / close": f"{outcome['coarse']:.2%} / {outcome['close']:.2%}",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument(
        "tracker", help="after ref, also supplies explorer unless a second ref is given"
    )
    parser.add_argument("explorer", nargs="?")
    parser.add_argument("--before", default="HEAD")
    parser.add_argument("--before-explorer")
    parser.add_argument("--guard", default="HEAD")
    parser.add_argument(
        "--simulator", default="HEAD", help="One simulator for both arms"
    )
    parser.add_argument("--before-guard", default="HEAD")
    parser.add_argument("--before-ground")
    parser.add_argument("--ground")
    parser.add_argument("--seed", type=int, default=2)
    parser.add_argument(
        "--seconds", type=int, default=20, choices=range(1, 91), metavar="1..90"
    )
    parser.add_argument(
        "--site",
        choices=["home", "factory", "factory-centre", "ranch", "both", "passages"],
        default="both",
    )
    parser.add_argument("--without", default="")
    modes = ("legacy", "depth", "phone")
    parser.add_argument("--mode", choices=modes, default="phone")
    parser.add_argument("--before-mode", choices=modes)
    parser.add_argument(
        "--flight-only",
        action="store_true",
        help="omit camera ablations in both arms, preserving full camera simulation",
    )
    wall_mode.option(parser)
    args = parser.parse_args()
    if not 0 <= args.seed < 2**64:
        parser.error("Seed must be an unsigned 64-bit integer")
    os.environ["SORTIE_SEED"] = str(args.seed)
    simulator = revision(args.simulator)
    start = time.monotonic()
    refs = [
        (
            revision(args.before),
            revision(args.before_explorer or args.before),
            revision(args.before_guard),
        ),
        (
            revision(args.tracker),
            revision(args.explorer or args.tracker),
            revision(args.guard),
        ),
    ]
    for _, _, guard in refs:
        simulator = simulator_ref(guard, simulator)
    sites = ["home", "factory"] if args.site == "both" else [args.site]
    scripted = args.site == "passages"
    if scripted:
        sites = list(PASSAGES)
    out = args.out.resolve()
    out.mkdir(parents=True)
    lines = [
        "# Simulated · real DroneTracker",
        "",
        "Three prescribed 15 s camera paths, raw tracker and simulated telemetry only. Count · share in region · seconds. No aircraft commands or guard decisions."
        if scripted
        else f"First {args.seconds} s or until touchdown or launch refusal. Count · share · seconds. A window can end in flight. A dash means untested. Each recovered picture counts once. Launch checks probe map travel after a refusal with stationary uncertainty, omitting additional drift and spread. Raw replay uses the same path without codec or transport. Earlier ScanSim coverage used a stand-in tracker.",
        "",
        f"Seed {args.seed}. Simulator {simulator}. Harness from this checkout ({revision('HEAD')}). Disabled effects — {args.without or 'none'}.",
        "",
    ]
    paired = not (args.flight_only or args.without)
    if not scripted:
        lines.extend(
            [
                f"Camera controls — {'paired at home' if paired else 'omitted'}. Handoff — {args.before_mode or args.mode} / {args.mode}.",
                "",
            ]
        )
    check_walls(simulator, args.walls)
    os.environ["SORTIE_WALLS"] = args.walls
    wall_mode.record(out, args.walls)
    measurements = []
    with tempfile.TemporaryDirectory(prefix="compare-") as temp:
        work = Path(temp)
        prepare(work)
        sources(work / "Sources", "DroneSimulated", simulator)
        for arm, (tracker, explorer, guard) in zip(
            ("before", "after"), refs, strict=True
        ):
            dst = out / arm
            dst.mkdir()
            print(
                f"{arm} C {tracker[:10]} G {explorer[:10]} A {guard[:10]}", flush=True
            )
            lines.append(f"- {arm.title()} C {tracker} G {explorer} A {guard}")
            mode = args.mode if arm == "after" else args.before_mode or args.mode
            check = args.ground if arm == "after" else args.before_ground
            ground = revision(check) if check else None
            if ground:
                lines.append(f"- {arm.title()} ground {ground}")
            binary = build(work, tracker, explorer, dst, guard, ground=ground)
            measurements.append(
                {
                    name: passage(binary, dst, name, args.without)
                    if scripted
                    else summary(
                        *measure(
                            binary, dst, name, args.seconds, args.without, mode, paired
                        )
                    )
                    for name in sites
                }
            )
    for name in sites:
        lines.extend(
            [
                "",
                f"## {PASSAGES.get(name, name.title())}",
                "",
                "| Measure | Before | After |",
                "|---|---:|---:|",
            ]
        )
        before, after = (run[name] for run in measurements)
        lines.extend(
            f"| {label} | {value} | {after[label]} |" for label, value in before.items()
        )
        if not scripted:
            lines.extend(
                compare_table(
                    *(rows(out / arm / f"{name}.jsonl") for arm in ("before", "after"))
                )
            )
            lines.extend(
                [
                    "",
                    f"[Before pictures and geometry](before/{name}/refusals.md) · [After pictures and geometry](after/{name}/refusals.md)",
                ]
            )
    lines.extend(
        [
            "",
            f"{time.monotonic() - start:.1f} s inside comparison, excluding setup and queue.",
            "",
        ]
    )
    report = wall_mode.label("\n".join(lines), args.walls)
    (out / "comparison.md").write_text(report)
    print(report)


if __name__ == "__main__":
    main()
