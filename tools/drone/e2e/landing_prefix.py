"""Simulated landing regression. A test-only wish near launch keeps both flights short."""

import json
import sys
import tempfile
from pathlib import Path

import batch
import compare


def stage(work):
    compare.prepare(work)
    root = work / "Sources"
    compare.sources(root, "DroneSimulated", compare.revision("70fe4e803"))
    # Change only the wish in a disposable copy of the harness. G still
    # supplies the map and budget. No landing command or clearance is injected.
    loss = root / "Compare/Loss.swift"
    original = loss.read_text()
    needle = "let wish = order.wish"
    if original.count(needle) != 1:
        raise ValueError("Review the early landing fixture")
    loss.write_text(
        original.replace(
            needle, "let wish = i >= 160 ? FlightWish(phase: .land) : order.wish"
        )
    )
    return root


def check(out):
    out.mkdir(parents=True)
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp)
        stage(work)
        binary = compare.build(
            work,
            compare.revision("7b0cdd3d7"),
            compare.revision("2db0eaff8"),
            out,
            compare.revision("be0738b54"),
            ground=compare.revision("829b2b1cb"),
        )
        for policy in ("none", "yes:4"):
            arm = out / policy
            arm.mkdir()
            (arm / "pilot").symlink_to(binary)
            try:
                path = batch.fly(arm, "home:1", 25, land_person=policy)
            finally:
                (arm / "pilot").unlink()
            result = batch.score(path)
            if not result or result["launch"] is None or result["contact"]:
                raise AssertionError(f"{policy} failed flight")
            end = result["end"]
            print(batch.landing_row(path, end), flush=True)
            events = json.loads((path / "landing.json").read_text())
            if not events or events[0]["kind"] != "ask":
                raise AssertionError("No landing question")
            if policy == "none":
                if end.descent is not None or not result["truncated"]:
                    raise AssertionError("Unprompted descent")
            elif end.proof != "person" or end.status != "landed":
                raise AssertionError("Missing person-confirmed touchdown")


if __name__ == "__main__":
    check(Path(sys.argv[1]).resolve())
