"""Summarize observation points in a completed stationary factory replay."""

import argparse
import json
from collections import defaultdict
from pathlib import Path
from statistics import median

from position_notice import WARNING


def interval(values):
    return [min(values), median(values), max(values)]


def summary(folder):
    if (folder / "exit").read_text().strip() != "0":
        raise ValueError("NO RESULT · stopped or failed replay")
    recorded = json.loads((folder / "result.json").read_text())
    frames = list(map(json.loads, (folder / "frames.jsonl").read_text().splitlines()))
    if (recorded["site"] != "factory" or len(frames) != 100
            or not all(r["submitted"] and r["grounded"] for r in frames)):
        raise ValueError("Expected all 100 delivered grounded factory frames")
    stages = defaultdict(list)
    for line in (folder / "trace.log").read_text().splitlines():
        if line.startswith("@"):
            stage, *terms = line.split()
            stages[stage].append(terms)
    if len(stages["@live"]) != 100 or len(stages["@exit"]) != 100:
        raise ValueError("Missing frame observations")
    keys = [list(map(int, row)) for row in stages["@key"]]
    if len(keys) != recorded["keys"]:
        raise ValueError("Missing key observations")
    corners, lifted, depth = zip(*keys, strict=True)
    visible = [list(map(int, row)) for row in stages["@visible"]]
    live, direct, ground, gimbal = zip(*(map(int, row) for row in stages["@live"]), strict=True)
    (start,) = stages["@start"]
    code, selected, ready, lidar, near, middle, far, bearings = map(int, start)
    ((candidates,),) = stages["@candidates"]
    return dict(
        positionWarning=WARNING, pictures=recorded["treatment"], result=recorded["all"],
        start=recorded["start"], maxPacketGap=max(r["packetGap"] for r in frames),
        minimumOverlap=min(r["overlap"] for r in frames), grounded=sum(ground),
        finiteGimbal=sum(gimbal), keys=len(keys), corners=sum(corners),
        withDepth=sum(depth), lifted=sum(lifted), retained=sum(n >= 12 for n in lifted),
        eligible=len(visible), points=sum(r[5] for r in visible),
        inRange=sum(r[3] for r in visible), inside=sum(r[4] for r in visible),
        energy=sum(r[1] for r in visible), pointsAndCells=[r[1:3] for r in visible],
        candidates=int(candidates), selected=selected, padResult=code, surveyReady=ready,
        surveyBins=[lidar, near, middle, far, bearings],
        centres=[int(row[0]) for row in stages["@centres"]],
        liveCorners=interval(live), bestDirect=interval(direct),
        calls={stage: len(stages[stage]) for stage in ("@agree", "@pad", "@unique", "@survey")},
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    root = parser.parse_args().root
    for key in ("legacy", "base"):
        print(json.dumps(summary(root / ("factory-" + key)), allow_nan=False))
