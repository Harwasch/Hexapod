"""Through-touchdown wind matrix. One guard and one onset per bounded queue job."""

import argparse
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import position_notice
import assumptions
import batch
import ceilings
import exits
import sensitivity
import wall_mode
from drift_compare import GUARDS

SPEEDS = (0, 6, 12, 15, 17, 25, 35, 45)
DEADLINE = 100
ONSET = ("climb", "hover")
TRACKER = "ea9853aa5"
HISTORICAL = "b04fb824135145f3d33612762cc8d183f50578a8db4516a3679ee921319dede7"


def inputs(speed, onset, gust):
    return {"wind": speed / 100, "wind_after_hover": int(onset == "hover"), "gusts": gust}


def cases(root, guard, onset):
    for gust in (0, 1):
        for speed in SPEEDS:
            for arm in sensitivity.ARMS:
                base = root / guard / onset / str(gust) / str(speed) / arm
                for home in (1, 4):
                    yield base, guard, onset, gust, speed, arm, home


def result(case, guard_ref=None):
    base, guard, onset, gust, speed, arm, home = case
    folder = base / f"homes-{home}"
    row = dict(guard=guard_ref or GUARDS[guard], start=onset, gust=gust, speed=speed, arm=arm, home=home)
    code = exits.code(folder)
    if code != 0:
        return row | {"missing": "timeout" if code in (124, 137) else f"exit {code}"}
    refs = json.loads((base / "refs.json").read_text())
    for key, ref in (sensitivity.REFS | dict(A=row["guard"], C=TRACKER)).items():
        if not refs[key].startswith(ref):
            raise ValueError(f"Wrong {key} in {base}")
    r = json.loads((folder / "outcome.json").read_text())
    air = r["air"]
    # Reproduce the original trials after the indoor picture model changed.
    old = refs["F"].startswith("809f7fc8e")
    overrides = inputs(speed, onset, gust)
    if not old:
        overrides["legacy_picture"] = 1
    expected = {"sha256": HISTORICAL if old else assumptions.settings()["sha256"],
                "overrides": overrides}
    if (r["assumptions"] != expected or air["model"] != "through-touchdown-v1"
            or r["seed"] != home or r["requestedSeconds"] != 30 or r["readings"] != "realistic"
            or r.get("ceiling") != (ceilings.label(arm) if arm != "real" else None)
            or r["contact"] != ("contactPhase" in air)
            or r["landed"] != ("landedOutsideConfirmedSpace" in air)
            or r["reachable"]["version"] != "reachable-v1"):
        raise ValueError(f"Invalid provenance or outcome in {folder}")
    scores = [r["reachable"][s][m]["score"] for s in ("room", "home")
              for m in ("surface", "coarse", "close")]
    return row | dict(contact=air.get("contactPhase"), outside=air.get("landedOutsideConfirmedSpace"),
                      drift=air["horizontalMetres"], seconds=air["airborneSeconds"], scores=scores,
                      landed=r["landed"], build=refs["F"])


def fly(root, guard, onset, budget):
    start = time.monotonic()
    dest = root / guard
    refs = sensitivity.REFS | dict(A=GUARDS[guard], C=TRACKER)
    os.environ.setdefault("SORTIE_MASK_CACHE", str(root / ".reachable-v1"))
    batch.compile_pilot(dest, refs, None, "own")

    def one(case):
        base, _, _, _, _, arm, home = case
        if time.monotonic() - start > budget - DEADLINE - 10:
            return
        folder = base / f"homes-{home}"
        if not folder.exists():
            batch.fly(base, f"homes:{home}", 30, scan_person="follow", land_person="none",
                      ceiling=sensitivity.ARMS[arm], inputs=base / "inputs.json", timeout_seconds=DEADLINE)
        print(round(time.monotonic() - start), position_notice.WARNING, result(case), flush=True)

    group = list(cases(root, guard, onset))
    for base, _, _, gust, speed, arm, _ in group[::2]:
        base.mkdir(exist_ok=True, parents=True)
        wall_mode.record(base, "own")
        for name in ("pilot", "refs.json"):
            link = base / name
            if not link.exists():
                os.link(dest / name, link)
            elif not link.samefile(dest / name):
                raise ValueError(f"Mixed builds in {base}")
        path = base / "inputs.json"
        expected = inputs(speed, onset, gust) | {"legacy_picture": 1}
        if path.exists() and json.loads(path.read_text()) != expected:
            raise ValueError(f"Input mismatch in {base}")
        path.write_text(json.dumps(expected))
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(one, group))


def table(root):
    rows = [result(case) for guard in GUARDS for start in ONSET for case in cases(root, guard, start)]
    (root / "through.json").write_text(json.dumps(position_notice.records(rows), indent=2))
    lines = []
    for guard in GUARDS.values():
        lines.extend([f"### Through touchdown with guard {guard}", "",
                      f"| Guard {guard} · onset | Gust | cm/s | Home | Arm | First contact | Outside | m | s | Room % | Home % |",
                      "|---|---|---:|---:|---|---|---|---:|---:|---|---|"])
        for r in rows:
            if r["guard"] != guard:
                continue
            fields = [r["start"], "yes" if r["gust"] else "no", r["speed"], r["home"], r["arm"]]
            if "missing" in r:
                fields += ["no result " + r["missing"]] + ["—"] * 5
            else:
                fields += [r["contact"] or "none", {True: "yes", False: "no", None: "incomplete"}[r["outside"]],
                           f"{r['drift']:.3f}", f"{r['seconds']:.2f}"]
                fields += [" / ".join(f"{v * 100:.2f}" for v in r["scores"][i:i + 3]) for i in (0, 3)]
            lines.append("| " + " | ".join(map(str, fields)) + " |")
        lines.append("")
    return position_notice.markdown("\n".join(lines))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--guard", choices=GUARDS)
    parser.add_argument("--start", choices=ONSET)
    parser.add_argument("--budget", type=int, default=1100)
    args = parser.parse_args()
    if args.guard and args.start and 120 <= args.budget <= 1100:
        fly(args.root.resolve(), args.guard, args.start, args.budget)
    elif not args.guard and not args.start:
        print(table(args.root.resolve()))
    else:
        parser.error("Choose a guard, start phase and 120–1100 s budget")
