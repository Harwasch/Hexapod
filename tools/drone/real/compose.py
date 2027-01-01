"""Compose local, trusted git revisions in a scratch package. No worktree edits."""

import os
import shutil
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
CACHE = Path.home() / ".cache/drone-scan/real-build"
BASE = "apps/ios/Modules/"


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True)


def resolve(ref):
    return git("rev-parse", "--verify", "--end-of-options", ref + "^{commit}").strip()


def insert(path, marker, extra):
    text = path.read_text()
    if text.count(marker) != 1:
        raise ValueError(f"unsupported interface {path.name}: {marker}")
    path.write_text(text.replace(marker, marker + extra))


def prepare(track, depth):
    work = CACHE / (track[:10] + "-" + depth[:10])
    os.environ["SWIFTPM_MODULECACHE_OVERRIDE"] = os.environ[
        "CLANG_MODULE_CACHE_PATH"
    ] = str(CACHE / "module-cache")
    os.environ["XDG_CACHE_HOME"] = str(CACHE / "cache")
    src = work / "Sources"
    src.mkdir(parents=True, exist_ok=True)
    for name in ("DroneKit", "DroneMission", "DroneExplore", "DroneTrack"):
        ref = track if name in ("DroneTrack", "DroneKit") else depth
        folder = BASE + name + "/Sources/"
        for path in git("ls-tree", "-r", "--name-only", ref, folder).splitlines():
            rel = path.removeprefix(folder)
            if rel.startswith("Simulated/"):
                continue
            dest = src / rel.replace("DroneExplore/", "Replay/")
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(git("show", ref + ":" + path))
    shutil.copy(HERE / "Replay.swift", src / "Replay/")
    shutil.copy(HERE / "Package.swift", work)
    cpp = src / "CTracking"
    swift = src / "DroneTrack"

    def source(file):
        return git("show", depth + ":" + BASE + "DroneTrack/Sources/" + file)

    # Keep the tracker's scale propagation in follow(). Import only the
    # optional quality output added to Patch.find by the distance branch.
    patch = cpp / "Patch.hpp"
    marker = "  bool find("

    def method(text):
        return text[text.index(marker) : text.index("\n  }", text.index(marker))]

    patch.write_text(
        patch.read_text().replace(
            method(patch.read_text()), method(source("CTracking/Patch.hpp"))
        )
    )
    stereo = cpp / "Stereo.hpp"

    # Chain.hpp owns the per-observation lag carried through the window.
    def observation(text):
        start = text.index("struct Observation {")
        return text[start : text.index("\n};", start)]

    distance = source("CTracking/Stereo.hpp")
    stereo.write_text(
        "#include <cstdio>\n"
        + distance.replace(observation(distance), observation(stereo.read_text()))
    )
    insert(
        stereo,
        "out[index] = float(z);",
        """
          if (publish)
            std::fprintf(stderr, "s %.17g %d %.17g %.17g %.17g %.17g %.17g %.17g\\n",
              now.time, index, norm(far->pose.p-now.pose.p), norm(near->pose.p-now.pose.p),
              common, std::hypot(1.,anglePixels)*sa, translation, .5*std::abs(v-u)/u);""",
    )
    # Import the corresponding warning delivery path across the C ABI.
    for name, needle in [
        ("include/CTracking.h", "dt_possible("),
        ("Tracking.cpp", "dt_possible("),
    ]:
        file = cpp / name
        if needle not in file.read_text():
            line = next(
                x for x in source("CTracking/" + name).splitlines() if needle in x
            )
            if name.endswith(".h"):
                insert(file, "DTState *dt_create(void);", "\n" + line)
            else:
                with file.open("a") as out:
                    out.write("\n" + line + "\n")
    seams = src / "DroneKit/Seams.swift"
    if "var possibleObstacles:" not in seams.read_text():
        contract = git(
            "show", depth + ":" + BASE + "DroneKit/Sources/DroneKit/Seams.swift"
        )
        field = next(
            line for line in contract.splitlines() if "var possibleObstacles:" in line
        )
        insert(seams, "public var clearRanges: ClearRanges?", "\n" + field)
    tracker = swift / "Tracker.swift"
    other = source("DroneTrack/Tracker.swift")

    def publication(text):
        start = text.index("    } else if ", text.index("    if !result.usableLock {"))
        return text[start : text.index("\n    }", start + 1)]

    tracker.write_text(
        tracker.read_text().replace(
            publication(tracker.read_text()), publication(other)
        )
    )
    if "stereoGrid(" in other:
        (swift / "StereoGrid.swift").write_text(source("DroneTrack/StereoGrid.swift"))
        file = cpp / "Tracking.cpp"
        text = file.read_text()
        marker = "  if (s->creditTime >= 0)"
        if text.count(marker) != 1:
            raise ValueError("unknown warning reset")
        file.write_text(
            text.replace(marker, "  s->window.possible.clear();\n" + marker)
        )
    volume = src / "Replay/Volume.swift"
    insert(volume, "var evidence = Tiles()", "\n  var replayVotes = Set<Key>()")
    insert(
        volume,
        "evidence.vote(key, solid: solid)",
        "\n    if !solid && state(key) == .free { replayVotes.insert(key) }",
    )
    import probes

    probes.instrument(src)
    return work


def build(track, depth):
    work = prepare(track, depth)
    subprocess.run(
        [
            "swift",
            "build",
            "--disable-sandbox",
            "-j",
            "4",
            "-c",
            "release",
            "--product",
            "Replay",
        ],
        cwd=work,
        env={**os.environ, "HOME": str(CACHE)},
        check=True,
    )
    return work / ".build/release/Replay"
