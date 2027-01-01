"""Read-only five-line trace of a simulated return, landing wish and descent."""

import argparse
import json
from pathlib import Path

import ends
import losses


def trace(folder):
    outcome = json.loads((folder / "outcome.json").read_text())
    ending = ends.Ending()
    returning = False
    first = final = land = previous = None
    down = None
    ticks = unverified = views = 0
    gain = [0.0] * 3
    scores = ("coarse", "close", "surface")
    for t in losses.rows(folder / "ticks.jsonl"):
        ending.observe(t)
        if t["flight"] == "grounded" and ending.descent is not None and down is None:
            down = t["time"]
        if previous is not None and t["flight"] == "flying":
            for i, field in enumerate(scores):
                gain[i] += t[field] - previous[field]
        previous = None
        if t["flight"] != "flying":
            continue
        # A regroup can resume exploration. returnReason alone persists.
        if land is None:
            if t["returning"] and not returning:
                first = first or t
                final = t
            returning = t["returning"]
            if not returning:
                final = None
        if t["phase"] == "land":
            land = land or t
            previous = t
            ticks += 1
            unverified += t.get("help") == "landingSiteUnverified"
            views += ends.registered(t)
    ending.finish(outcome)
    if ending.status != "landed" or land is None or down is None:
        raise ValueError(f"{folder} needs a complete flight with a landing wish")
    name = f"Simulated {folder.parent.name}/{folder.name}"

    def reason(row):
        if row is None:
            return "none recorded"
        return f"{row.get('returnReason') or 'unknown'} at {row['time']:.2f} s"

    stop = final or land
    # Counts include the tick that requested descent while still flying.
    # The next tick is the first observation of physical landing.

    person = "no landing script"
    if (folder / "landing.json").exists():
        events = losses.landing_events(folder)
        ask = next((e for e in events if e["kind"] == "ask"), None)
        yes = next((e for e in events if e["kind"] == "yes"), None)
        person = f"asked at {ask['time']:.2f} s" if ask else "no question"
        person += f", yes at {yes['time']:.2f} s" if yes else ", no confirmation"
    return [
        f"{name} · first return {reason(first)}, final return {reason(final)}",
        (
            f"At {stop['time']:.2f} s battery {stop['battery']}%, home unscanned "
            f"{1 - stop['coarse']:.2%} coarse and {1 - stop['close']:.2%} close"
        ),
        (
            f"LAND wish at {land['time']:.2f} s ({land.get('padWaitReason', 'unknown')}), "
            f"{ticks / 20:.2f} s flying, {unverified / 20:.2f} s site unverified, {views} registered views"
        ),
        (
            f"{person}, descent at {ending.descent:.2f} s by {ending.who} ({ending.proof}), "
            f"down at {down:.2f} s"
        ),
        "Gain during LAND in percentage points · "
        + ", ".join(f"{s} {100 * g:.3f}" for s, g in zip(scores, gain, strict=True)),
    ]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("flight", type=Path, nargs="+")
    for folder in parser.parse_args().flight:
        print(*trace(folder), sep="\n")
