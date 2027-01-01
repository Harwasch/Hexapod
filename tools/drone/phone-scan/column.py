"""Isolated Swift simulator. Record the guard's own launch sweep, including failures."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
import os
import shutil
import owner

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "e2e"))
import batch
import compare


def insert(path, token, before):
    src = path.read_text()
    if src.count(token) != 1:
        raise ValueError(f"Missing unique site {token}")
    path.write_text(src.replace(token, before + token))


def instrument(root):
    # Trace only in the staged test binary. No input, guard or map change.
    insert(root / "DroneKit/FlightGuard.swift",
           "        let d = space.freeTravel(from: position, along: unit, halfExtents: swept, limit: distance)",
           r'''        if launching {
          let values: [Double] = [time, position.x, position.y, position.z, sweptBody.x, sweptBody.y, margin, extra, drift, discrepancy, swept.x, swept.y, swept.z, distance]
          let line = values.map { String($0) }.joined(separator: " ")
          FileHandle.standardError.write(Data(("sweep " + line + "\n").utf8))
        }
''')


def run():
    p = argparse.ArgumentParser()
    p.add_argument("out", type=Path)
    p.add_argument("--jobs", type=int, choices=range(1, 5), default=3)
    p.add_argument("--site", choices=["homes", "factory", "ranch"])
    p.add_argument("--seconds", default=11, type=int, choices=range(11, 61))
    p.add_argument("--confirm",type=Path,metavar="PRIOR_SWEEPS",help="Opt into a simulator-only hand clearance trial")
    p.add_argument("--mode",choices=["measured","pictures","control"],default="measured")
    p.add_argument("--reuse",type=Path)
    p.add_argument("--review-hz", type=int, choices=[5,15], default=5,
                   help="Visibility samples per second. Objections always use 5 Hz.")
    a = p.parse_args()
    folder = a.out.resolve()
    refs = dict.fromkeys("ACGS", "HEAD")
    source = compare.sources
    def staged(root, module, commit):
        source(root, module, commit)
        if module == "DroneKit":
            instrument(root)
        if module == "DroneExplore" and a.confirm:
            owner.stage(root)
    compare.sources = staged
    if folder.exists():
        p.error("Use a new output directory")
    if a.reuse:
        if not a.confirm or not (a.reuse/"sizes.json").is_file():
            p.error("Reuse only a staged confirmation build")
        folder.mkdir(parents=True)
        for file in ["pilot","walls.json","refs.json"]:
            shutil.copy2(a.reuse/file,folder/file)
    else:
        batch.compile_pilot(folder, refs, None)
    if a.confirm:
        sizes = json.dumps(owner.requests(a.confirm))
        (folder/"sizes.json").write_text(sizes)
        os.environ.update(TEST_CONFIRMED="yes", TEST_SIZES=sizes, TEST_REVIEW_HZ=str(a.review_hz))
        meta=folder/"refs.json"
        state = json.loads(meta.read_text())
        state["phone_scan"]="legacy" if a.mode=="control" else a.mode
        state["test_only_confirmation"]=True
        state["review_hz"]=a.review_hz
        meta.write_text(json.dumps(state,indent=2))
    sites = [a.site] if a.site else ["homes", "factory", "ranch"]
    def trial(key):
        d = batch.fly(folder, key, a.seconds)
        report = json.loads((d / "outcome.json").read_text())
        lines = set()
        for line in (d / "worker.log").read_text().splitlines():
            if line.startswith("sweep "):
                lines.add(tuple(map(float,line.split()[1:])))
        with (d / "sweeps.txt").open("w") as out:
            for row in sorted(lines):
                print(*row, file=out)
        print("column",key,len(lines),report.get("launch"),report["last"],flush=True)
    keys = [f"{name}:{seed}" for name in sites for seed in range(1, 9 if name=="homes" else 19)]
    with ThreadPoolExecutor(a.jobs) as pool:
        list(pool.map(trial,keys))


if __name__ == "__main__":
    run()
