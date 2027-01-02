"""Test contact and clearance against both the source and quantised geometry."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import json

import numpy as np
from build import scene
from grade import BAY, NURSERY, PIER, WELL, ground
from grid import survey
from mill import half
from shared.check import state
from shared.geometry import K, X, Y


def clearance(date, box, parts, v, group, m):
    quantum = np.ptp(v, axis=0) / (K * 65535)
    # The section and terrain must have exactly coincident boundary vertices.
    p = {part["name"]: part for part in parts}

    def points(name):
        return v[np.unique(group(p[name]))] / K

    assert np.all(abs(box["section"][0] - [0, 0, -1.24]) <= quantum)
    assert np.all(abs(box["section"][1][:2] - [X, Y]) <= quantum[:2])
    top = set(map(tuple, points("rug")))
    assert all(q[2] < -1.24 + quantum[2] or tuple(q) in top for q in points("section"))

    # Check independent components in the plan view. The bridge ends at
    # the vessel and the wall. The two contacts are intentional.
    def separate(a, b):
        overlap = np.minimum(box[a][1], box[b][1]) - np.maximum(box[a][0], box[b][0])
        assert not np.all(overlap > 0), (a, b, overlap)

    if date == "mar":
        separate("bund", "vessel")
        separate("bund", "gantry")
        separate("vessel", "brickwork")
        resting = ["brickwork", "vessel", "bund", "gantry"]
    elif date == "jul":
        resting = [
            "brickwork",
            "enclosure",
            "sheet",
            "reclaimed",
            "salvage",
            "rubble",
            "sampler",
        ]
        for i, name in enumerate(resting):
            for other in resting[:i]:
                if {name, other} != {"enclosure", "sheet"}:
                    separate(name, other)
        lo, hi = box["sheet"]
        assert np.all(lo[:2] > [0.68, 1.78]) and np.all(hi[:2] < [6.94, 9.09])
    else:
        resting = ["brickwork"]
        for index, (x, y, *_) in enumerate(NURSERY, 1):
            top = box[f"crown{index:02}"][1][2]
            assert 2 <= top - ground(x, y) <= 3, (index, top - ground(x, y))
        assert box["grape"][1][2] < box["brickwork"][1][2]
        # Keep whole triangles outside the reveal. A loose leaf in the
        # aperture has no masonry behind it to support the runner.
        centre = PIER + 1.5 * BAY
        xs = v[group(p["grape"]), 0] / K
        assert np.all(
            (xs.max(axis=1) <= centre - half) | (xs.min(axis=1) >= centre + half)
        )
        assert sum(t == "stake" for _, t, _ in m.sites) == 6
        for name in scene.movable:
            if name in box:
                separate("well", name)
        x, y = WELL
        assert np.all(box["well"][0] < [x, y, 0]) and np.all(box["well"][1] > [x, y, 1])
        assert not any(key in p for key in ("vessel", "enclosure", "gantry"))
    assert all(0 <= x <= X and 0 <= y <= Y for _, _, (x, y, _) in m.sites)
    for name in resting:
        assert abs(box[name][0][2]) <= quantum[2], (name, box[name][0][2])


def check(root, grid):
    files = list(root.iterdir())
    assert len(files) == 10
    assert json.loads(grid.read_text()) == survey()
    for day in ("mar", "jul", "dec", "sim"):
        level = ground if day in ("dec", "sim") else lambda x, y: np.zeros_like(x)
        state(root, day, scene, level, [], clearance)
    for path in sorted(files):
        size = path.stat().st_size
        assert size <= (1000000 if path.suffix == ".mesh" else 700000)
        print(path.name, size)
    print("Total bytes", sum(path.stat().st_size for path in files))


if __name__ == "__main__":
    check(Path(sys.argv[1]), Path(sys.argv[2]))
