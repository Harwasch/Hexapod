"""Fixed trajectory replay. The only inputs are simulated paths and six named public metric files."""

import argparse
import csv
import json
import math
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import assumptions
import batch
import compare
import position_probe
from position_notice import WARNING


REFS = dict(A="81e0b7f2a", C="ea9853aa5", G="f66b93ba7", S="f302b3e0a", ground="829b2b1cb")
SINGLES = ("height", "angles", "holes", "noise", "drift", "scale", "bound", "sigma",
           "focal", "centre", "distortion", "readout", "delay", "telemetry",
           "light", "exposure", "speed", "turn", "shake", "plain", "unique", "physical")
OVERRIDES = {"readout": {"readout": .024}, "exposure": {"shutter_room": 1/60},
             "legacy": {"legacy_picture": 1}}


def build(out):
    refs = {k: compare.revision(v) for k, v in REFS.items()}
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        compare.prepare(work)
        compare.sources(work / "Sources", "DroneSimulated", refs["S"])
        binary = compare.build(work, refs["C"], refs["G"], out, refs["A"],
                               ground=refs["ground"], observe=position_probe.install)
        batch.check_frames(out, binary)
        shutil.copy2(binary, out / "observe")
    (out / "refs.json").write_text(json.dumps(refs | {"warning": WARNING}, indent=2))


def yawed(q, angle):
    x, y, z, w = q
    c, s = math.cos(angle / 2), -math.sin(angle / 2)
    return [x*c + z*s, y*c + w*s, z*c - x*s, w*c - y*s]


def motion(rows, choices):
    """Retain the recorded launch. Stay on the same geometric route at 10 Hz."""
    for i, original in enumerate(rows):
        j = 40 + (i - 40) * 3 if i > 40 and "speed" in choices else i
        if j >= len(rows):
            return
        row = dict(original)
        t = max(0, (i - 40) / 10)
        delta = 0
        if "turn" in choices:
            delta += math.radians(30) * math.sin(2*t)
        if "shake" in choices:
            delta += math.radians(2) * math.sin(2*math.pi*3*t)
        for key in ("camera", "body"):
            pose = rows[j][key]
            row[key] = pose | {"rotation": yawed(pose["rotation"], delta)}
        for key in ("telemetry", "rawTelemetry"):
            packet = rows[j].get(key)
            if not packet:
                row[key] = None
                continue
            offset = packet["receivedAt"] - rows[j]["time"]
            attitude = packet["attitude"].copy()
            attitude[1] = math.remainder(attitude[1] + delta, 2*math.pi)
            x, y, z = packet["velocity"]
            speed = 3 if j != i else 1
            c, s = math.cos(delta), math.sin(delta)
            v = [speed*(x*c + z*s), speed*y, speed*(z*c - x*s)]
            row[key] = packet | dict(receivedAt=row["time"] + offset, velocity=v, attitude=attitude)
        yield row


def reasons(frames, trace):
    seen = iter(line.split() for line in trace if line.startswith("@exit "))
    for frame in frames:
        if not frame["submitted"]:
            continue
        if frame["start"] == "scan-refused":
            frame["reason"] = "scan-refused"
            continue
        event = next(seen, None)
        if event is None or abs(float(event[1]) - frame["stamp"]) > 1e-7:
            raise ValueError(f"Unmatched tracker exit at {frame['n']}")
        frame["reason"] = "lock" if frame["lock"] else (
            "post-fit" if event[2] == "candidate" else event[2])
        if frame["lock"] and (frame.get("error") is None or frame.get("bound") is None):
            raise ValueError("Missing lock accuracy")
    if next(seen, None) is not None:
        raise ValueError("Unmatched tracker event")


def stats(rows):
    locked = [r for r in rows if r["lock"]]
    return dict(n=len(rows), locks=len(locked), past=sum(r["error"] > r["bound"] for r in locked),
                reasons=dict(Counter(r["reason"] for r in rows if not r["lock"])))


def measure(out, paths, site, treatment, *, lens=None):
    choices = set(treatment.split("+"))
    if lens is not None:
        if not treatment.startswith("edge-") or Path(treatment).name != treatment:
            raise ValueError(treatment)
    elif not choices <= {*SINGLES, "base", "legacy"}:
        raise ValueError(treatment)
    folder = out / (site + "-" + treatment)
    folder.mkdir()
    source = paths / ("factory" if site == "factory" else f"metre/{site}") / "trace.jsonl"
    rows = [json.loads(line) for line in source.read_text().splitlines()]
    if choices & {"turn", "shake", "speed"}:
        rows = list(motion(rows, choices))
        source = folder / "motion.jsonl"
        source.write_text("".join(json.dumps(r) + "\n" for r in rows))
    config = folder / "inputs.json"
    config.write_text(json.dumps({k: v for c in choices for k, v in OVERRIDES.get(c, {}).items()}))
    inputs = assumptions.settings(config)
    env = dict(os.environ, SORTIE_INPUTS=json.dumps(inputs), SORTIE_SEED="2",
               SORTIE_WALLS="own" if "unique" in choices else "same",
               DRONE_READINGS="perfect-readings", SWIFT_DETERMINISTIC_HASHING="1",
               POSITION_PLAIN=str(int("plain" in choices)))
    env.pop("POSITION_LENS", None)
    if lens is not None:
        env["POSITION_LENS"] = json.dumps(lens, allow_nan=False)
    if site == "factory":
        env["POSITION_DETAIL"] = "1"
    cmd = [out / "observe", "position", site, source, treatment, sys.executable, compare.HERE / "codec.py"]
    with (folder / "trace.log").open("wb") as log:
        log.write((WARNING + "\n").encode())
        log.flush()
        result = subprocess.run(["timeout", "-k", "3", "210", *cmd], env=env, stderr=log,
                                stdout=subprocess.PIPE)
    (folder / "exit").write_text(str(result.returncode))
    if result.returncode:
        raise RuntimeError(f"{folder}: NO RESULT, exit {result.returncode}")
    frames = [json.loads(line) for line in result.stdout.splitlines()]
    if len(frames) != len(rows) or any(r["n"] != i for i, r in enumerate(frames)):
        raise ValueError("Incomplete path")
    reasons(frames, (folder / "trace.log").read_text().splitlines())
    (folder / "frames.jsonl").write_text("".join(json.dumps(r) + "\n" for r in frames))
    submitted = [r for r in frames if r["submitted"]]
    record = dict(warning=WARNING, site=site, treatment=treatment, start=frames[0]["start"],
                  keys=frames[0]["keys"], all=stats(submitted), sha256=inputs["sha256"],
                  covered=stats([r for r in submitted if r["overlap"] >= .2]))
    if lens is not None:
        record["lens"] = lens
    (folder / "result.json").write_text(json.dumps(record, indent=2))
    print(WARNING, site, treatment, record["all"], record["covered"], flush=True)


def public(folder):
    rows = []
    # Only the six whole-route metric exports. Never enumerate a data directory.
    counts = {"1_xyz": 202, "1_rpy": 177, "1_desk": 147, "1_room": 355,
              "3_nostructure_notexture_far": 108, "2_large_with_loop": 1404}
    for name, count in counts.items():
        with (folder / (name + "-whole-feed-rgbd-helpers.csv")).open() as stream:
            recorded = list(csv.DictReader(stream))
        if len(recorded) != count:
            raise ValueError(f"Unexpected whole-feed length for {name}")
        rows.extend(r for r in recorded if float(r["covered"]) >= .2)
    return Counter(r["check"] for r in rows if not int(r["lock"])), len(rows)


def variation(a, b):
    a, b = Counter(a), Counter(b)
    if not a.total() or not b.total():
        return None
    return sum(abs(a[k]/a.total() - b[k]/b.total()) for k in a.keys() | b.keys()) / 2


def report(out, public_folder):
    mix, n = public(public_folder)
    accepted = mix.copy()
    del accepted["scan-refused"]
    lines = [WARNING, "", f"Public covered {n - mix.total()}/{n}, refusals {dict(mix)}", "",
             "| Treatment | Known | Covered known | Past | Median cm | TV / accepted | Refusals on covered |",
             "|---|---:|---:|---:|---:|---:|---|"]
    for folder in sorted(out.iterdir()):
        if not folder.is_dir():
            continue
        if not (folder / "result.json").exists() or (folder / "exit").read_text().strip() != "0":
            lines.append(f"| {folder.name} | NO RESULT | | | | |")
            continue
        row = json.loads((folder / "result.json").read_text())
        a, c = row["all"], row["covered"]
        distances = [variation(c["reasons"], mix), variation(c["reasons"], accepted)]
        if c["reasons"].get("scan-refused"):
            distances[1] = None
        tv = " / ".join("—" if d is None else f"{d:.3f}" for d in distances)
        with (folder / "frames.jsonl").open() as stream:
            errors = [r["error"] * 100 for r in map(json.loads, stream)
                      if r["lock"] and r["overlap"] >= .2]
        if len(errors) != c["locks"]:
            raise ValueError(f"Missing covered lock accuracy in {folder}")
        median = f"{statistics.median(errors):.2f}" if errors else "—"
        lines.append(f"| {folder.name} | {a['locks']}/{a['n']} | {c['locks']}/{c['n']} | "
                     f"{a['past']} | {median} | {tv} | {c['reasons']} |")
    text = "\n".join(lines) + "\n"
    (out / "position.md").write_text(text)
    print(text)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--public", type=Path)
    parser.add_argument("--paths", type=Path)
    parser.add_argument("--build", action="store_true")
    parser.add_argument("--arms", nargs="+")
    args = parser.parse_args()
    if args.build:
        build(args.out)
    failed = False
    if args.paths:
        work = [("home", t) for t in (args.arms or ["base", *SINGLES])]
        if not args.arms:
            work = [("factory", "legacy"), ("factory", "base"), *work]
        with ThreadPoolExecutor(3) as pool:
            jobs = [pool.submit(measure, args.out, args.paths, *job) for job in work]
            for job in jobs:
                try:
                    job.result()
                except Exception as exc:
                    failed = True
                    print(f"NO RESULT · {exc}", file=sys.stderr)
    if args.public:
        report(args.out, args.public)
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
