"""Run F's batch with G's diagnostics in the temporary pilot and summary.

Run at the repository root with F's harness. Apply only F's receiver change
to the joined simulation. Scoring and exit status stay with F.
"""

import json
import sys
import os
import subprocess
from collections import Counter
from pathlib import Path


# The joined guard predates F's decoder. Only the receiver bridge and
# simulated telemetry delivery change. In particular, never replace the
# joined guard, its sweep calculation or the aircraft dynamics with F's.
READINGS = "7faac9177"
JOINED = "70fe4e803"


def stage_readings(root, module, commit):
    if module not in ("DroneSimulated", "DroneKit"):
        return
    if not commit.startswith(JOINED):
        raise ValueError(f"Use --guard {JOINED} --simulator {JOINED}")
    prefix = "apps/ios/Modules/DroneKit/Sources/"
    if module == "DroneKit":
        path = "DroneKit/Neo2/SimulatedReceiver.swift"
        (root / path).write_bytes(
            subprocess.check_output(["git", "show", f"{READINGS}:{prefix}{path}"])
        )
        return
    dst = root / module
    (dst / "Readings.swift").write_bytes(
        subprocess.check_output(["git", "show", f"{READINGS}:{prefix}Simulated/Readings.swift"])
    )
    patch = subprocess.check_output(
        ["git", "diff", READINGS + "^", READINGS, "--", prefix + "Simulated/SimulatedDrone.swift"]
    )
    if not patch or b"readings.enqueue" not in patch:
        raise ValueError("Missing the pinned F receiver change")
    # A cloud TMPDIR can be inside the checkout. Avoid applying paths
    # relative to that checkout or silently skipping every patch hunk.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_CEILING_DIRECTORIES"] = str(dst.resolve().parent)
    subprocess.run(["git", "apply", "-p7", "-"], cwd=dst, input=patch, check=True, env=env)
    staged = (dst / "SimulatedDrone.swift").read_text()
    if "readings.enqueue(" not in staged or "readings.receive(at: now)" not in staged:
        raise ValueError("Pilot does not contain both ends of the delayed receiver")


def refusal_table(lines):
    blocked = Counter()
    turns = pictures = sweeps = 0
    previous = 0
    gain = last = 0.0
    turning = False
    for line in lines:
        tick = json.loads(line)
        if tick["flight"] != "flying":
            continue
        visited = tick.get("visited", 0)
        score = tick["coarseAtTick"]
        if turning:
            gain += score - last
            sweeps += max(0, visited - previous)
        last = score
        turning = tick["phase"] == "turn"
        if tick["phase"] == "turn":
            turns += 1
            pictures += int(tick.get("n") is not None and tick["lock"])
        previous = visited
        if tick["reason"] == "blocked":
            cause = (tick["causes"] or ["unclassified"])[0]
            blocked[(cause, tick["request"])] += 1
    return blocked, turns, pictures, sweeps, gain


def instrument(work):
    path = work / "Sources/Compare/Direction.swift"
    text = path.read_text()
    if "let visited, routeCount: Int?" not in text or "visited: (view." not in text:
        raise RuntimeError("Expected F's Direction.Tick layout at 7faac9177")
    text = text.replace(
        "let visited, routeCount: Int?",
        """let visited, routeCount: Int?
    let request: String
    let coarseAtTick: Double
    let viewpoints: Int?
    let settlingSeconds: Double?
    let returnReason, padWaitReason, searchReason, routeIssue: String?""",
        1,
    )
    text = text.replace(
        "visited: (view.",
        """request: Refusal.request(wish, input.telemetry),
      coarseAtTick: coarseAtTick,
      viewpoints: (view.descendant("viewpoints") as? Int) ?? (view.descendant("visited") as? [P])?.count,
      settlingSeconds: view.descendant("settlingSeconds") as? Double,
      returnReason: view.descendant("returnReason") as? String,
      padWaitReason: view.descendant("padWaitReason") as? String,
      searchReason: view.descendant("searchReason") as? String,
      routeIssue: view.descendant("routeIssue") as? String,
      visited: (view.""",
        1,
    )
    # Sample the existing scorer before the current wish can affect motion.
    loss = path.with_name("Loss.swift")
    code = loss.read_text()
    pattern = "input, i: i, n: arriving?.row.n, state: state, wish: wish,"
    if code.count(pattern) != 1 or text.count("state: SimulationState, wish: FlightWish,") != 1:
        raise ValueError("Unexpected pilot signature")
    loss.write_text(code.replace(pattern, pattern + " coarseAtTick: plan.coarse,"))
    path.write_text(text.replace("state: SimulationState, wish: FlightWish,",
                                 "state: SimulationState, wish: FlightWish, coarseAtTick: Double,"))


def activity(lines):
    seconds = changes = 0
    previous = views = settling = reason = None
    waiting = 0
    waits = Counter()
    issues = Counter()
    for line in lines:
        tick = json.loads(line)
        if tick["flight"] != "flying":
            previous = None
            continue
        seconds += 0.05
        if "waiting" in tick:
            waiting += tick["waiting"] and tick["phase"] == "hover"
            settling = waiting * 0.05
        phase = tick["phase"]
        changes += {previous, phase} == {"hover", "explore"}
        previous = phase
        if tick.get("viewpoints") is not None:
            views = tick["viewpoints"]
        if tick.get("settlingSeconds") is not None:
            settling = tick["settlingSeconds"]
        reason = reason or tick.get("returnReason")
        if tick.get("padWaitReason"):
            waits[tick["padWaitReason"]] += 1
        if tick.get("routeIssue"):
            issues[tick["routeIssue"]] += 1
    return [
        str(views) if views is not None else "—",
        f"{60 * views / seconds:.2f}" if seconds and views is not None else "—",
        f"{settling:.2f}" if settling is not None else "—",
        str(changes),
        reason or "—",
        waits.most_common(1)[0][0] if waits else "—",
        issues.most_common(1)[0][0] if issues else "—",
    ]


def append_report(out, keys):
    lines = [
        "",
        "### Simulated · real DroneTracker · completed viewpoints",
        "",
        "| Flight | Views | Views per flying minute | Settling s | Hover ↔ explore | First return | Main pad wait | Main route obstruction |",
        "|---|--:|--:|--:|--:|---|---|---|",
    ]
    for key in keys:
        name = key.replace(":", "-")
        ticks = out / name / "ticks.jsonl"
        if ticks.exists():
            with ticks.open() as stream:
                lines.append("| " + " | ".join([name, *activity(stream)]) + " |")
    lines.extend(["", "Real tracker · F realistic controller readings " + READINGS,
        "", "| Flight | Turning s | Locked turn pictures | Views ending a turn | Coarse gain during turns, pp (real tracker) |",
        "|---|--:|--:|--:|--:|"])
    refusals = []
    for key in keys:
        name = key.replace(":", "-")
        ticks = out / name / "ticks.jsonl"
        if not ticks.exists():
            continue
        with ticks.open() as stream:
            blocked, turns, pictures, sweeps, gain = refusal_table(stream)
        lines.append(f"| {name} | {turns * .05:.2f} | {pictures} | {sweeps} | {100 * gain:.3f} |")
        for (cause, wish), n in blocked.most_common():
            refusals.append(f"| {name} | {cause} | {wish} | {n * .05:.2f} |")
    lines.extend(["", "| Flight | First blocked condition | Wish | Seconds |",
                  "|---|---|---|--:|", *refusals])
    text = "\n".join(lines)
    print(text)
    with (out / "summary.md").open("a") as stream:
        print(text, file=stream)


def main():
    sys.path.insert(0, str(Path.cwd() / "tools/drone/e2e"))
    import batch
    import compare

    os.environ["DRONE_READINGS"] = "realistic"
    prepare, report = compare.prepare, batch.report
    original = compare.sources

    def sources(root, module, commit):
        original(root, module, commit)
        stage_readings(root, module, commit)

    compare.sources = sources

    def prepare_pilot(work):
        prepare(work)
        instrument(work)

    def report_flight(out, keys, stall):
        failed = report(out, keys, stall)
        if not keys[0].startswith("survey:"):
            append_report(out, keys)
        return failed

    compare.prepare = prepare_pilot
    compile_pilot = batch.compile_pilot

    def compile_once(out, refs, image):
        if (out / "pilot").exists():
            raise ValueError("Use fresh output. F's ordinary pilot has the same source refs.")
        compile_pilot(out, refs, image)
        (out / "readings.json").write_text(json.dumps({"mode":"realistic", "source":READINGS}))

    batch.compile_pilot = compile_once
    batch.report = report_flight
    batch.main()


if __name__ == "__main__":
    main()
