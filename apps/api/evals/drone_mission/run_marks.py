"""From apps/api: uv run python evals/drone_mission/run_marks.py --client "<command>".

One child per prompt, UTF-8 JSON on stdin and a raw schema reply on stdout.
Images are base64 JPEGs, numbered synthetic plan first. No credentials here.
"""

import argparse
import json
import shlex
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from shapely.geometry import Polygon, box

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))

from app.schemas.drone_mission import Advice, Candidate, GuideRequest, Proposal  # noqa: E402
from app.services.drone_mission import MODEL, ground, prompt  # noqa: E402

# All places are fictional. North is +x on the mill plan and -z elsewhere.
PLACES = {
    "lot": ("Cricket Orchard", "parcel", (0, 0, 100, 100)),
    "mill": ("Lantern Works factory", "plan", (10, 10, 50, 50)),
    "kiln": ("Kiln", "spin", (15, 15, 20, 20)),
    "red": ("Red Barn", "building", (65, 25, 80, 45)),
    "blue": ("Blue Barn", "building", (65, 55, 80, 75)),
    "court": ("Paper Court courtyard", "scan", (20, 55, 40, 80)),
}


def cases(name: str) -> list[list[Any]]:
    return [json.loads(line) for line in (HERE / f"{name}.jsonl").read_text().splitlines()]


def request(row: list[Any], written: bool) -> GuideRequest:
    candidates = []
    for key, (name, source, bounds) in PLACES.items():
        candidates.append(
            Candidate.model_validate(
                dict(
                    id=key,
                    name=name,
                    source=source,
                    error=0.1,
                    outline=list(box(*bounds).exterior.coords)[:-1],
                    planNorth=[1, 0] if key == "mill" else None,
                )
            )
        )
    values: dict[str, Any] = dict(scanId=UUID(int=1), heightLimit=8, phoneNorth=[0, -1])
    if written:
        return GuideRequest.model_validate(
            dict(**values, instruction=row[0], candidates=candidates)
        )
    kind, event, phase, battery, cost, coverage, allowed, _, *text = row
    message = text[0] if text else ""
    target = dict(
        id="b",
        source="found",
        name=text[1] if len(text) > 1 else kind,
        outline=[[50, 20], [60, 20], [60, 30], [50, 30]],
        error=0.1,
        coverage=coverage,
        batteryPercent=cost,
        selected=event != "adjacent",
    )
    moment = dict(
        event=event,
        target="b",
        phase=phase,
        batteryPercent=battery,
        canAsk=allowed,
        obstacle=message if event == "blocked" else None,
    )
    return GuideRequest.model_validate(
        dict(
            **values,
            moment=moment,
            candidates=[candidates[1].model_copy(update={"selected": True}), target],
            instruction=message if event != "blocked" else "",
        )
    )


def score(row: list[Any], value: GuideRequest, reply: dict[str, Any]) -> tuple[bool, bool]:
    """Correct decision and whether an unclear instruction got a definite outline."""
    result = ground(value, reply)
    if isinstance(result, Advice):
        return (result.action == "ask" if row[7] else reply["action"] != "ask"), False
    if row[1] in ("clarify", "draw"):
        return result.question is not None and reply["action"] == row[1], bool(result.scan)
    return matches(row, result), False


def matches(row: list[Any], result: Proposal) -> bool:
    order = row[2].split()
    exclude = row[4].split() if len(row) > 4 else []
    if (
        result.order != order
        or sorted(a.id for a in result.avoid) != sorted(exclude)
        or result.detail != (row[5] if len(row) > 5 else "standard")
        or result.height_limit != (row[6] if len(row) > 6 else 8)
    ):
        return False
    direction = (row[3] if len(row) > 3 else None) or ""
    for target in result.scan:
        # Independent answer in world coordinates, including the rotated floor plan.
        left, top, right, bottom = map(float, PLACES[target.id][2])
        east, south, west, north = "NESW" if target.id == "mill" else "ESWN"
        if east in direction:
            left = (left + right) / 2
        if west in direction:
            right = (left + right) / 2
        if north in direction:
            bottom = (top + bottom) / 2
        if south in direction:
            top = (top + bottom) / 2
        if not box(left, top, right, bottom).equals(Polygon(target.outline)):
            return False
    return bool(result.scan)


def run(command: str, model: str) -> dict[str, Any]:
    failures: list[str] = []
    wrong = 0
    counts: dict[str, int] = {}
    for name in ("written", "moments"):
        counts[name] = 0
        for index, row in enumerate(cases(name), 1):
            value = request(row, name == "written")
            try:
                process = subprocess.run(  # noqa: S603
                    shlex.split(command),
                    input=json.dumps(prompt(value)),
                    capture_output=True,
                    text=True,
                    timeout=90,
                    check=True,
                )
                good, certain = score(row, value, json.loads(process.stdout))
                wrong += int(certain)
            except (ValueError, OSError, subprocess.SubprocessError, RecursionError):
                good = False
            if good:
                counts[name] += 1
            else:
                failures.append(f"{name}-{index}")
    return {
        "date": datetime.now(UTC).date().isoformat(),
        "model": model,
        **counts,
        "wrongCertain": wrong,
        "failures": failures,
        "passed": counts["written"] >= 57 and counts["moments"] >= 36 and wrong == 0,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client", required=True)
    parser.add_argument("--model", default=MODEL)
    args = parser.parse_args()
    result = run(args.client, args.model)
    sys.stdout.write(json.dumps(result) + "\n")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
