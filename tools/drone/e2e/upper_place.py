"""A separate ceiling experiment. No real-arm comparisons or acceptance gates."""

import argparse
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import air_trials
import batch
import door_wind
import exits
import sensitivity


def run(root, guard, home, wind):
    batch.compile_pilot(root, sensitivity.REFS | dict(A=guard, C=air_trials.TRACKER), None, "own")
    os.environ.setdefault("SORTIE_MASK_CACHE", str(root / "masks"))
    inputs = root / "upper-input.json"
    overrides = dict(wind=wind / 100, wind_after_hover=1, legacy_picture=1)
    if inputs.exists() and json.loads(inputs.read_text()) != overrides:
        raise ValueError("Changed wind")
    inputs.write_text(json.dumps(overrides))

    def one(interval):
        base = root / f"proof-{interval}"
        door_wind.stage(root, base)
        folder = batch.fly(base, f"homes:{home}", 30, scan_person="follow", land_person="none",
                           ceiling="map,pose", timeout_seconds=100, inputs=inputs, proof=interval)
        prefix = f"| {interval or 'each picture'} | "
        if exits.code(folder) != 0:
            return prefix + "NO RESULT | — | — | — | — |"
        out = json.loads((folder / "outcome.json").read_text())
        proof = out["upperLimit"]
        offered = proof["offered"]
        if (proof["interval"] != interval or proof["limit"] != .10 or not offered
                or any(b - a + 1e-9 < interval or b <= a for a, b in zip(offered, offered[1:]))):
            raise ValueError("Wrong place schedule")
        ticks = [json.loads(t) for t in (folder / "ticks.jsonl").read_text().splitlines()]
        if any("UPPER LIMIT" not in t["ceiling"] for t in ticks):
            raise ValueError("Missing marker")
        scores = [" / ".join(f"{out['reachable'][scope][m]['score']:.2%}"
                  for m in ("surface", "coarse", "close")) for scope in ("room", "home")]
        accepted = len(proof["confirmed"]) if "confirmed" in proof else "unknown"
        return (prefix + f"{len(offered)} | {accepted} | {scores[0]} | {scores[1]} | "
                f"{out['air'].get('contactPhase', 'none')} |")

    with ThreadPoolExecutor(4) as pool:
        lines = list(pool.map(one, [0, 4, 8, 16]))
    text = "\n".join([f"### UPPER LIMIT · guard {guard} · homes:{home} · {wind} cm/s after hover", "",
                      "| UPPER LIMIT · proof interval s | Offered | Confirmed | Room 3D / coarse / close | Home 3D / coarse / close | Contact |",
                      "|---|---|---|---|---|---|", *lines, ""])
    (root / f"upper-{home}.md").write_text(text)
    print(text)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--guard", default="81e0b7f2a")
    parser.add_argument("--home", type=int, choices=(1, 4), default=1)
    parser.add_argument("--wind", type=int, choices=(0, 6, 9, 12), default=6)
    args = parser.parse_args()
    run(args.root.resolve(), args.guard, args.home, args.wind)
