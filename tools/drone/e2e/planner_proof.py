"""Seed-paired guarded regression for the picture/plan handoff. No wall sleeps."""

import argparse
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import air_trials
import batch
import exits
import planning
import sensitivity
import wall_mode
from position_notice import NOTICE


def check(folder, plant):
    if exits.code(folder) != 0:
        raise ValueError(f"NO RESULT {folder}")
    events = json.loads((folder / "planner.json").read_text())["events"]
    ticks = list(map(json.loads, (folder / "ticks.jsonl").open()))
    if not events:
        raise ValueError(f"No planner answer at {folder}")
    for e in events:
        start = e["tick"]
        end = e.get("resolved", start)
        if e["status"] == "used" and (ticks[end]["stamp"] != e["stamp"] or end - start > 4):
            raise ValueError("Used an old answer")
    if plant:
        first = events[0]
        start = first["tick"]
        later = start + plant // 50_000_000
        if first["delayNS"] != plant or len(ticks) <= later or len(events) < 2:
            raise ValueError("Slow request did not resume")
        if plant > 200_000_000 and (first["status"] != "timeout" or first["resolved"] != start + 4):
            raise ValueError("Missed 200 ms deadline")
        if any(t["phase"] != "hover" for t in ticks[start:later]):
            raise ValueError("Movement during planner hold")
        if any(t["reason"] == "stale" and t["action"] == "land" for t in ticks):
            raise ValueError("Stale landing")
    return ticks


def run(root):
    refs = sensitivity.REFS | dict(A="81e0b7f2a", C=air_trials.TRACKER)
    batch.compile_pilot(root, refs, None, "own")
    os.environ.setdefault("SORTIE_MASK_CACHE", str(root / "masks"))
    arms = [(str(f), f, None) for f in (0, 1, 2, 4)]
    arms.extend((f"plant-{ms}", 0, ms * 1000000) for ms in (100, 500, 2000, 10000))
    arms.append(("replay", 2, None))
    path = root / "inputs.json"
    path.write_text(json.dumps(dict(legacy_picture=1)))
    dirs = []
    lines = [NOTICE, "", "| Home | Factor / plant ms | Room 3D / coarse / close % | Home 3D / coarse / close % | Contact | Last |",
             "|---|---|---|---|---|---|"]
    for name, factor, plant in arms:
        base = root / name
        base.mkdir(exist_ok=True)
        wall_mode.record(base, "own")
        for file in ("refs.json", "pilot"):
            if not (base / file).exists():
                os.link(root / file, base / file)
            elif not (base / file).samefile(root / file):
                raise ValueError("Changed pilot")
        def one(home):
            key = f"homes:{home}"
            opt = planning.options(factor, root / "2" if name == "replay" else None, key, plant)
            return batch.fly(base, key, 30, scan_person="follow", land_person="none",
                             inputs=path, timeout_seconds=120, planner=opt)
        with ThreadPoolExecutor(2) as pool:
            for folder in pool.map(one, [1, 4]):
                ticks = check(folder, plant)
                if name == "replay" and ticks != check(root / "2" / folder.name, None):
                    raise ValueError(f"Replay tick mismatch at {folder}")
                dirs.append(folder)
                out = json.loads((folder / "outcome.json").read_text())
                scores = [" / ".join(f"{out['reachable'][scope][m]['score']:.2%}"
                          for m in ("surface", "coarse", "close")) for scope in ("room", "home")]
                lines.append(f"| {folder.name} | {name} | {scores[0]} | {scores[1]} | {out['contact']} | {out['last']} |")
    report = "\n".join(lines) + "\n\n" + planning.table(dirs, root) + "\n"
    (root / "planner.md").write_text(report)
    print(report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    run(parser.parse_args().root.resolve())
