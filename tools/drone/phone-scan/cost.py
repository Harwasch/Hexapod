"""Isolate the shaft gate on the factory report's flying stack, without a checkout."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REFS = {
    "A": "ee8df9467",
    "C": "165ab6ec4",
    "G": "f66b93ba7",
    "S": "f302b3e0a",
    "F": "96faa0081",
}
RULE = "60e20f770"


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def replace(path, old, new):
    text = path.read_text()
    if text.count(old) != 1:
        raise ValueError(f"Unexpected {path} around {old}")
    path.write_text(text.replace(old, new))


def restrict(root):
    # The newer explorer also has warning retirement. Keep its decisions
    # identical. Intercept only the two free votes, pad waiver and coarse votes.
    src = "apps/ios/Modules/DroneExplore/Sources/DroneExplore/"
    volume = root / "DroneExplore/Volume.swift"
    atlas = root / "DroneExplore/SurveyGrid.swift"
    ref = git("show", f"{RULE}:{src}Volume.swift")
    start = ref.index("  var launchRise")
    stop = ref.index("  var atlas:")
    replace(volume, "  var atlas:", ref[start:stop] + "  var atlas:")
    for name in ["free", "candidates"]:
        old = f"for key in {name} where !blocked.contains(key)"
        replace(volume, old, old + " && (!spin || volume.inShaft(key))")
    old = "return evidence.intact(key.tile) && pad.contains(key.column)"
    replace(volume, old, old.replace("return ", "return inShaft(key) && "))
    replace(
        volume,
        "atlas?.observe(view, spin: spin)",
        "atlas?.observe(view, spin: spin, obstaclesOnly: spin)",
    )
    if atlas.read_text().strip() != git("show", f"c291e4d46:{src}SurveyGrid.swift"):
        raise ValueError("Unexpected atlas")
    atlas.write_text(git("show", f"{RULE}:{src}SurveyGrid.swift") + "\n")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("seeds", type=int, nargs="+", choices=range(1, 17))
    parser.add_argument("--jobs", type=int, choices=range(1, 5), default=3)
    parser.add_argument("--only", choices=["before", "shaft"])
    args = parser.parse_args()
    if len(set(args.seeds)) != len(args.seeds):
        parser.error("Use each seed once")
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    refs = {k: git("rev-parse", v) for k, v in REFS.items()}
    with tempfile.TemporaryDirectory() as temp:
        repo = Path(temp)
        os.environ["GIT_DIR"] = git("rev-parse", "--absolute-git-dir")
        os.environ["GIT_WORK_TREE"] = temp
        with subprocess.Popen(
            ["git", "archive", refs["F"], "apps/ios/Modules", "tools/drone"],
            stdout=subprocess.PIPE,
        ) as archive:
            subprocess.run(["tar", "-x", "-C", temp], stdin=archive.stdout, check=True)
            if archive.wait():
                raise RuntimeError("Could not stage the harness")
        os.chdir(repo)
        sys.path.insert(0, str(repo / "tools/drone/e2e"))
        import batch
        import compare
        import wall_mode

        work = repo / "comparison"
        work.mkdir()
        compare.prepare(work)
        # Extend only the dispatch range, preserving the seed % 8 layouts.
        replace(
            work / "Sources/Compare/World.swift",
            'case "homes" where (1...8)',
            'case "homes" where (1...16)',
        )
        compare.sources(work / "Sources", "DroneSimulated", refs["S"])
        original = compare.sources

        def stage(root, module, commit):
            original(root, module, commit)
            if module == "DroneExplore":
                restrict(root)

        for mode in ("before", "shaft"):
            if args.only and args.only != mode:
                continue
            folder = out / mode
            folder.mkdir()
            if mode == "shaft":
                compare.sources = stage
            binary = compare.build(work, refs["C"], refs["G"], folder, refs["A"])
            shutil.copy2(binary, folder / "pilot")
            wall_mode.record(folder, "own")
            meta = dict(
                refs, rule=RULE if mode == "shaft" else None, layouts="seed % 8"
            )
            (folder / "refs.json").write_text(json.dumps(meta, indent=2))
            with ThreadPoolExecutor(args.jobs) as pool:
                flights = [
                    pool.submit(batch.fly, folder, f"homes:{i}", 60) for i in args.seeds
                ]
                for future in flights:
                    run = future.result()
                    print(mode, (run / "outcome.json").read_text(), flush=True)


if __name__ == "__main__":
    main()
