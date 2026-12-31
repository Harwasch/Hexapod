"""Run F's batch with G's diagnostics in the temporary pilot and summary.

Run at the root of the F checkout. The benchmark's decisions, flight scoring
and exit status stay with F. Only its private build copy gets extra tick fields.
"""

import json
import sys
from collections import Counter
from pathlib import Path


def instrument(work):
    path = work / "Sources/Compare/Direction.swift"
    text = path.read_text()
    if "let visited, routeCount: Int?" not in text or "visited: (view." not in text:
        raise RuntimeError("Expected F's Direction.Tick layout at b212b96a0")
    text = text.replace(
        "let visited, routeCount: Int?",
        """let visited, routeCount: Int?
    let viewpoints: Int?
    let settlingSeconds: Double?
    let returnReason, padWaitReason, searchReason, routeIssue: String?""",
        1,
    )
    text = text.replace(
        "visited: (view.",
        """viewpoints: view.descendant("viewpoints") as? Int,
      settlingSeconds: view.descendant("settlingSeconds") as? Double,
      returnReason: view.descendant("returnReason") as? String,
      padWaitReason: view.descendant("padWaitReason") as? String,
      searchReason: view.descendant("searchReason") as? String,
      routeIssue: view.descendant("routeIssue") as? String,
      visited: (view.""",
        1,
    )
    path.write_text(text)


def activity(lines):
    seconds = changes = 0
    previous = views = settling = reason = None
    waits = Counter()
    issues = Counter()
    for line in lines:
        tick = json.loads(line)
        if tick["flight"] != "flying":
            previous = None
            continue
        seconds += 0.05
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
    text = "\n".join(lines)
    print(text)
    with (out / "summary.md").open("a") as stream:
        print(text, file=stream)


def main():
    sys.path.insert(0, str(Path.cwd() / "tools/drone/e2e"))
    import batch
    import compare

    prepare, report = compare.prepare, batch.report

    def prepare_pilot(work):
        prepare(work)
        instrument(work)

    def report_flight(out, keys, stall):
        failed = report(out, keys, stall)
        if not keys[0].startswith("survey:"):
            append_report(out, keys)
        return failed

    compare.prepare = prepare_pilot
    batch.report = report_flight
    batch.main()


if __name__ == "__main__":
    main()
