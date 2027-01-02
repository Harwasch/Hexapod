"""Replay the 256 historical rows in bounded compile jobs. Two old guards share each input."""

import argparse
import fcntl
import hashlib
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import air_trials as air
import assumptions
import batch
import compare
import door_wind
import exits
import position_notice
import sensitivity

ARCHIVE = Path(__file__).with_name("through-archive.jsonl")
QUEUE = Path.home() / ".cache/drone-scan/bin/compile"
DRY = (0, 5, 28, 62, 124)


def key(row):
    return tuple(row[k] for k in ("start", "gust", "speed", "arm", "home"))


def archive():
    rows = [json.loads(line) for line in ARCHIVE.read_text().splitlines()]
    expected = [(ref, case[2:]) for ref in air.GUARDS.values() for start in air.ONSET
                for case in air.cases(Path("."), "candidate", start)]
    if [(r["guard"], key(r)) for r in rows] != expected:
        raise ValueError("Archive inputs changed")
    return rows


def selected(dry):
    return list(DRY if dry else range(128))


def pin(root, manifest):
    root.mkdir(parents=True, exist_ok=True)
    path = root / "manifest.json"
    if path.exists():
        if json.loads(path.read_text()) != manifest:
            raise ValueError("Different guard, harness or settings. Use a fresh directory.")
    elif any(p.name != ".lock" for p in root.iterdir()):
        raise ValueError("Unidentified output. Use a fresh directory.")
    else:
        path.write_text(json.dumps(manifest, indent=2))


def manifest(guard, dry):
    refs = sensitivity.REFS | dict(A=guard, C=air.TRACKER, F="HEAD")
    return dict(refs={k: compare.revision(v) for k, v in refs.items()}, dry=dry,
                archive=hashlib.sha256(ARCHIVE.read_bytes()).hexdigest(),
                truth=assumptions.settings()["sha256"], positionWarning=position_notice.WARNING)


def charges(folder):
    gap = None
    active = False
    events = []
    with (folder / "ticks.jsonl").open() as stream:
        for line in stream:
            tick = json.loads(line)
            charge = tick["charge"]
            gap = charge.get("acceptedLaunchGap", gap)
            descent = tick["landing"] or tick["action"] in ("land", "forceLand") or tick["flight"] == "landing"
            if descent and (not active or tick["action"] in ("land", "forceLand")):
                events.append(charge | {k: tick.get(k) for k in
                              ("i", "time", "action", "flight", "reason", "estimate", "bound")}
                              | dict(acceptedLaunchGap=gap))
            active = descent
    return events


def save(path, row):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(row, allow_nan=False))
    tmp.replace(path)


def worker(root, config, indices):
    started = time.monotonic()
    pin(root, config)
    refs = config["refs"]
    os.environ.update(SORTIE_MASK_CACHE=str(root / "masks"), SORTIE_CHARGE="1")
    batch.compile_pilot(root, refs, None, "own")
    if json.loads((root / "refs.json").read_text()) != refs:
        raise ValueError("Wrong pilot")
    pilot = hashlib.sha256((root / "pilot").read_bytes()).hexdigest()
    identity = root / "pilot.sha256"
    if identity.exists() and identity.read_text() != pilot:
        raise ValueError("Pilot changed")
    identity.write_text(pilot)
    rows = archive()

    def one(i):
        if time.monotonic() - started > 1070 - air.DEADLINE:
            return
        start, gust, speed, arm, home = key(rows[i])
        base = root / f"case-{i:03}"
        door_wind.stage(root, base)
        path = base / "inputs.json"
        overrides = air.inputs(speed, start, gust) | dict(legacy_picture=1)
        if path.exists() and json.loads(path.read_text()) != overrides:
            raise ValueError("Different inputs")
        path.write_text(json.dumps(overrides))
        folder = base / f"homes-{home}"
        # Never adopt partial output. Preserve earlier attempts separately.
        if folder.exists() and exits.code(folder) != 0:
            folder.rename(base / f"stopped-{time.time_ns()}")
        if not folder.exists():
            batch.fly(base, f"homes:{home}", 30, scan_person="follow", land_person="none",
                      ceiling=sensitivity.ARMS[arm], inputs=path, timeout_seconds=air.DEADLINE)
        row = air.result((base, "candidate", *key(rows[i])), refs["A"])
        events = [] if "missing" in row else charges(folder)
        if row.get("landed") and not events:
            raise ValueError(f"Missing landing trace in {folder}")
        save(base / "sample.json", dict(row=row, landings=events, config=config, pilot=pilot,
                                        positionWarning=position_notice.WARNING))
        print(position_notice.WARNING, i, row.get("missing", "recorded"), flush=True)

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(one, indices))


def read(root, config, indices):
    found = {}
    for i in indices:
        path = root / f"case-{i:03}" / "sample.json"
        if not path.exists():
            continue
        sample = json.loads(path.read_text())
        if (sample["config"] != config or sample["pilot"] != (root / "pilot.sha256").read_text()
                or sample["row"]["guard"] != config["refs"]["A"]):
            raise ValueError(f"Mixed pilot in {path}")
        found[i] = sample
    return found


def fields(row):
    if "missing" in row:
        return "NO RESULT " + row["missing"]
    if row["seconds"] == 0:
        return "NO LAUNCH"
    scores = [" / ".join(f"{v:.2%}" for v in row["scores"][i:i + 3]) for i in (0, 3)]
    outside = {True: "outside", False: "inside", None: "unfinished"}[row["outside"]]
    return (f"{scores[0]} · {scores[1]} · {row['contact'] or 'clear'} · {outside} · "
            f"{row['drift']:.3f} m · {row['seconds']:.2f} s")


def report(root, config, found):
    history = archive()
    guard = config["refs"]["A"]
    out = [f"# Through touchdown · guard {guard}", "", position_notice.NOTICE, "",
           "Two historical guards share each candidate flight. Historical map,pose has no place proofs.",
           "Room 3D / coarse / close · home 3D / coarse / close · contact phase · touchdown · drift · airborne time.",
           "", f"| Onset gust cm/s arm seed | Historical guard | Historical | {guard[:9]} |",
           "|---|---|---|---|"]
    contacts, landings, mismatches = [], [], []
    for i, sample in sorted(found.items()):
        row = sample["row"]
        if key(row) != key(history[i]):
            raise ValueError("Case order changed")
        for old in (history[i], history[i+128]):
            label = " ".join(map(str, key(old)))
            out.append(f"| {label} | {old['guard']} | {fields(old)} | {fields(row)} |")
            if config["dry"] and guard.startswith(old["guard"]):
                expected = {k: v for k, v in old.items() if k not in ("build", "guard", "positionWarning")}
                actual = {k: v for k, v in row.items() if k not in ("build", "guard")}
                if actual != expected:
                    mismatches.append(i)
        if row.get("contact"):
            contacts.append(f"- {guard[:9]} {label} · {row['contact']}")
        for charge in sample["landings"]:
            landings.append(dict(case=i, guard=guard, input=key(row), charge=charge,
                                 positionWarning=position_notice.WARNING))
    missing = [i for i, s in found.items() if "missing" in s["row"]]
    grounded = [i for i, s in found.items() if s["row"].get("seconds") == 0]
    out.extend(["", f"## Candidate contacts with seeds ({len(contacts)})", *contacts,
                "", f"Distinct candidates with results {len(found)-len(missing)} of {len(found)}.",
                f"NO LAUNCH indices {grounded}.", f"NO RESULT indices {missing}.", ""])
    save(root / "landings.json", landings)
    text = "\n".join(out)
    (root / "comparison.md").write_text(text)
    print(text)
    if mismatches:
        raise ValueError(f"Archive mismatch at {mismatches}")
    if missing:
        raise SystemExit(2)
    if config["dry"] and guard.startswith("81e0b7f2a"):
        print(f"{len(found)} exact archived rows")


def run(args):
    root = args.root.resolve()
    config = manifest(args.guard, args.dry)
    if args.slice is not None:
        worker(root, config, json.loads(args.slice))
        return
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        pin(root, config)
        indices = selected(args.dry)
        found = read(root, config, indices)
        # One attempt per incomplete case per invocation. A stopped flight
        # is never counted and is eligible on the next explicit resume.
        left = [i for i in indices if i not in found or "missing" in found[i]["row"]]
        while left:
            command = [QUEUE, "timeout", "-k", "5", "1140", sys.executable, Path(__file__).resolve(),
                       root, "--guard", config["refs"]["A"], "--slice", json.dumps(left)]
            if args.dry:
                command.append("--dry")
            before = {i: (root / f"case-{i:03}" / "sample.json").stat().st_mtime_ns
                      for i in left if i in found}
            subprocess.run(command, check=True, env=dict(os.environ, HEAVY_CPUS="4"))
            found = read(root, config, indices)
            remaining = [i for i in left if i not in found or
                         (root / f"case-{i:03}" / "sample.json").stat().st_mtime_ns == before.get(i)]
            if remaining == left:
                raise RuntimeError("Slice made no progress")
            left = remaining
        report(root, config, found)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--guard", required=True)
    parser.add_argument("--dry", action="store_true")
    parser.add_argument("--slice", help=argparse.SUPPRESS)
    run(parser.parse_args())
