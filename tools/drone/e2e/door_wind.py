"""Door opens during a prescribed request. Only the small smoke subset runs by default."""

import argparse
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import air_trials
import batch
import exits
import sensitivity
import wall_mode
from position_notice import NOTICE

PHASES = ("climb", "hover", "step10", "step20", "step30", "turn", "descent", "landing")
SMOKE = ("climb-6-0-1", "hover-9-0.5-4", "step20-12-2-1", "landing-12-0-4")


def cases():
    for phase in PHASES:
        for speed in (6, 9, 12):
            for rise in (0, .5, 2):
                for seed in (1, 4):
                    yield dict(phase=phase, speed=speed, rise=rise, seed=seed)


def name(row):
    return "{phase}-{speed}-{rise}-{seed}".format(**row)


def qualified(row, event):
    if event is None:
        return False
    if event["phase"] != row["phase"]:
        raise ValueError("Wrong onset")
    return True


def result(root, row):
    folder = root / name(row) / f"homes-{row['seed']}"
    prefix = f"| {name(row)} | "
    if exits.code(folder) != 0:
        return prefix + "NO RESULT | — | — | — | — |"
    out = json.loads((folder / "outcome.json").read_text())
    if out.get("doorWind") != row or out["seed"] != row["seed"]:
        raise ValueError("Wrong treatment")
    if not qualified(row, out.get("triggered")):
        return prefix + "unexercised | — | — | — | — |"
    scores = [" / ".join(f"{out['reachable'][scope][m]['score']:.2%}"
              for m in ("surface", "coarse", "close")) for scope in ("room", "home")]
    return (prefix + f"{out['triggered']['time']:.2f} | {scores[0]} | {scores[1]} | "
            f"{out['air'].get('contactPhase', 'none')} | {out['air']['horizontalMetres']:.3f} |")


def stage(root, base):
    base.mkdir(exist_ok=True, parents=True)
    wall_mode.record(base, "own")
    for file in ("pilot", "refs.json"):
        if not (base / file).exists():
            os.link(root / file, base / file)
        if not (base / file).samefile(root / file):
            raise ValueError("Different pilot")


def run(root, guard, offset=None):
    refs = sensitivity.REFS | dict(A=guard, C=air_trials.TRACKER)
    batch.compile_pilot(root, refs, None, "own")
    os.environ.setdefault("SORTIE_MASK_CACHE", str(root / "masks"))
    rows = list(cases())
    subset = ([r for r in rows if name(r) in SMOKE] if offset is None
              else rows[offset:offset + 8])

    def fly(row):
        base = root / name(row)
        stage(root, base)
        batch.fly(base, f"homes:{row['seed']}", 30, scan_person="follow", land_person="none",
                  door_wind=row, timeout_seconds=air_trials.DEADLINE)

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(fly, subset))
    selected = [r for r in rows if (root / name(r)).exists()]
    text = "\n".join([f"### Door wind · guard {guard}", "", NOTICE, "",
                      "Linear rise times are guesses. The last number is both plan and seed.", "",
                      "| Phase-cm/s-rise s-seed | Onset s | Room 3D / coarse / close | Home 3D / coarse / close | Contact | Drift m |",
                      "|---|---|---|---|---|---|", *(result(root, r) for r in selected), ""])
    (root / "door.md").write_text(text)
    print(text)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--guard", default="533e4627a")
    parser.add_argument("--offset", type=int, choices=range(0, 144, 8))
    args = parser.parse_args()
    run(args.root.resolve(), args.guard, args.offset)
