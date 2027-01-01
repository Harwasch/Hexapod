"""Build the app's own flight loop with any guard, tracker, explorer and simulator commits."""

import shutil
import subprocess
from pathlib import Path

from compare import MODULES, revision, sources

ROOT = Path(__file__).resolve().parents[3]
TREES = ("apps/ios/App", "apps/ios/Modules", "tools/drone/e2e", "tools/drone/sim")
SITES = {"home", "homes"}


def lay_out(work, refs):
    """The checkout's own files in the same places, with each commit's module put over them."""
    names = subprocess.check_output(["git", "ls-files", "-z", *TREES], text=True)
    for name in names.split("\0")[:-1]:
        target = work / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, target, follow_symlinks=False)
    modules = work / MODULES
    for module, key in (("DroneKit", "A"), ("DroneTrack", "C"), ("DroneExplore", "G")):
        sources(modules / module / "Sources", module, refs[key])
    plant = work / "simulator"
    sources(plant, "DroneSimulated", refs["S"])
    simulated = modules / "DroneKit/Sources/Simulated"
    shutil.rmtree(simulated)
    shutil.move(plant / "DroneSimulated", simulated)


def build(work, refs):
    lay_out(work, refs)
    package = work / "tools/drone/e2e"
    command = ["swift", "build", "--package-path", str(package), "--product"]
    command += ["PhoneFlight", "--disable-sandbox", "--jobs", "2", "-c", "release"]
    # The app's files are shared through @testable, and its checks stay on.
    command += ["-Xswiftc", "-DDEBUG", "-Xswiftc", "-enable-testing"]
    if subprocess.run(command, check=False).returncode:
        kinds = ("guard A", "tracker C", "explorer G", "simulator S")
        chosen = ", ".join(f"{k} {refs[k[-1]][:9]}" for k in kinds)
        raise SystemExit(
            f"The app at {revision('HEAD')[:9]} does not build with {chosen}. "
            "--loop phone needs commits with the interface this checkout's app uses."
        )
    return package / ".build/release/PhoneFlight"
