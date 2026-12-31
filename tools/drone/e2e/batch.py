"""Full simulated batteries with the real tracker, in parallel, outside the shared machine.

Any mix of guard (A), tracker (C), explorer (G) and simulator (S) commits flies the same
harness. One core and about 150 MB per flight. Existing flights are kept, so an interrupted
batch resumes with the same command.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
os.chdir(HERE.parents[2])


def compile_pilot(out, refs):
    from compare import build, prepare, revision, sources

    refs = {key: revision(value) for key, value in refs.items()}
    old = out / "refs.json"
    if (out / "pilot").exists():
        if json.loads(old.read_text()) != refs:
            sys.exit(f"{out} holds other commits. Use a new directory.")
        return
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="batch-") as temp:
        work = Path(temp)
        prepare(work)
        sources(work / "Sources", "DroneSimulated", refs["S"])
        binary = build(work, refs["C"], refs["G"], out, refs["A"])
        old.write_text(json.dumps(refs, indent=2))
        shutil.copy2(binary, out / "pilot")


def fly(out, key, seconds):
    site, seed = key.split(":")
    folder = out / f"{site}-{seed}"
    if (folder / "outcome.json").exists():
        return folder
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir()
    env = dict(
        os.environ,
        SORTIE_DIRECTION="1",
        SORTIE_SECONDS=str(seconds),
        SORTIE_SEED=seed,
        SORTIE_MODE="phone",
        SORTIE_METRE="0",
        SORTIE_WITHOUT="",
        SWIFT_DETERMINISTIC_HASHING="1",
        OMP_NUM_THREADS="1",
        OPENBLAS_NUM_THREADS="1",
    )
    with (folder / "worker.log").open("wb") as log:
        code = subprocess.run(
            [out / "pilot", "loss", site, folder, sys.executable, HERE / "codec.py"],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            check=False,
        ).returncode
    print("ended", folder.name, code, flush=True)
    return folder


def score(folder):
    if not (folder / "outcome.json").exists():
        return None
    outcome = json.loads((folder / "outcome.json").read_text())
    locked = beyond = pictures = 0
    worst = survey = 0.0
    with (folder / "ticks.jsonl").open() as lines:
        for line in lines:
            t = json.loads(line)
            survey += 0.05 * (t["phase"] == "explore" and t["flight"] == "flying")
            if t.get("n") is None:
                continue
            pictures += 1
            if t.get("allowance") is not None and t.get("error") is not None:
                locked += 1
                ratio = t["error"] / t["allowance"]
                worst = max(worst, ratio)
                beyond += ratio > 1
    return {
        **outcome,
        "pictures": pictures,
        "locked": locked,
        "beyond": beyond,
        "worst": worst,
        "survey": survey,
    }


def report(out, keys):
    refs = json.loads((out / "refs.json").read_text())
    lines = [
        "# Simulated · real DroneTracker · whole batteries",
        "",
        " ".join(f"{key} {value[:9]}" for key, value in refs.items()),
        "",
        "| Flight | Seconds | Exploring | Battery left | Coarse | Close | Locked | Past bound | Worst error / bound | Contact | Home error | Last reason |",
        "|---|--:|--:|--:|--:|--:|--:|--:|--:|---|--:|---|",
    ]
    failed = []
    for key in keys:
        name = key.replace(":", "-")
        s = score(out / name)
        if not s:
            lines.append(f"| {name} | no outcome |" + " |" * 10)
            failed.append(name)
            continue
        home = s.get("landingError")
        lines.append(
            f"| {name} | {s['time']:.0f} | {s['survey']:.0f} | {s['remaining']:.0f}% | {s['coarse']:.1%} "
            f"| {s['close']:.1%} | {s['locked']}/{s['pictures']} | {s['beyond']} | {s['worst']:.2f} "
            f"| {s['contact']} | {'—' if home is None else f'{home * 100:.0f} cm'} | {s.get('last')} |"
        )
        if s["contact"] or s["beyond"] or not s["landed"] or (home or 0) > 1:
            failed.append(name)
    lines += [
        "",
        "Safety passes when every flight lands, touches nothing, ends within 1 m of its start and has no "
        "position past its stated bound. Coverage is reported, not judged.",
        "",
        "PASS" if not failed else "FAIL " + ", ".join(failed),
        "",
    ]
    (out / "summary.md").write_text("\n".join(lines))
    print("\n".join(lines))
    return bool(failed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("flights", nargs="+", help="site:seed or site:first-last")
    for flag, name in (("guard", "A"), ("tracker", "C"), ("explorer", "G"), ("simulator", "S")):
        parser.add_argument("--" + flag, dest=name, default="HEAD")
    parser.add_argument("--jobs", type=int, default=len(os.sched_getaffinity(0)))
    parser.add_argument("--seconds", type=int, default=750)
    args = parser.parse_args()
    keys = []
    for item in args.flights:
        site, seeds = item.split(":")
        first, _, last = seeds.partition("-")
        keys += [f"{site}:{n}" for n in range(int(first), int(last or first) + 1)]
    out = args.out.resolve()
    compile_pilot(out, {key: getattr(args, key) for key in "ACGS"})
    with ThreadPoolExecutor(args.jobs) as pool:
        list(pool.map(lambda key: fly(out, key, args.seconds), keys))
    sys.exit(report(out, keys))


if __name__ == "__main__":
    main()
