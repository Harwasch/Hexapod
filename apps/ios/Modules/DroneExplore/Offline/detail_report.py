"""Read the frozen reachable-v1 score and verify the raw contact sheet."""

import json
import sys
from pathlib import Path


def report(folder):
    result = json.loads((folder / "outcome.json").read_text())
    assert result["reachable"]["version"] == "reachable-v1"
    scope = result["reachable"]["room"]
    frames = []
    overview = []
    passes = []
    for line in (folder / "worker.log").read_text().splitlines():
        if line.startswith("ROOM_V1 "):
            frames.append(list(map(float, line.split()[1:])))
        if line.startswith("ROOM_PICTURE "):
            _, t, k, *_ = line.split()
            if int(k) == 1:
                overview.append(float(t))
        if line.startswith("ROOM_END "):
            passes.append(
                (*line.split()[1:], *(round(x * 100, 2) for x in frames[-1][4:6]))
            )
    if not frames:
        print(folder, "no scored cameras")
        return
    _, n, _, blur, raw, sharp, _ = frames[-1]
    assert abs(raw - scope["surface"]["score"]) < 1e-6
    print(
        folder.parent.parent.name,
        folder.name,
        "overview",
        len(overview),
        round(max(overview, default=0), 2),
        "passes (s,pass,cumulative pictures,3D,sharp)",
        passes,
        "3D sharp close blurred",
        *[
            round(100 * x, 2)
            for x in (raw, sharp, scope["close"]["score"], blur / max(n, 1))
        ],
        "battery contact landed",
        result["remaining"],
        result["contact"],
        result["landed"],
    )


if __name__ == "__main__":
    for path in sorted(Path(sys.argv[1]).glob("*/all/homes-*/outcome.json")):
        report(path.parent)
