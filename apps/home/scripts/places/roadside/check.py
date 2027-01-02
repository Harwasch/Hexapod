"""Audit the physical scene and the supplied service grid against the packed files."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np
from build import scene
from grade import ROAD, ground
from shared.check import check
from work import SITES


def clearance(date, box, parts, v, group, m):
    if date in ("jul", "dec"):
        if date == "jul":
            assert box["service"][1][1] < box["rail"][0][1]
        else:
            assert "service" not in box
        assert box["closure"][1][1] < box["rail"][0][1]
        assert box["rail"][1][1] < ROAD
        for x, y in [(4.79, 5.35), (8.13, 5.87)] if date == "jul" else [(6.1, 5.35)]:
            for n in scene.movable:
                if n not in box:
                    continue
                lo, hi = box[n]
                gap = np.maximum(0, np.maximum(lo[:2] - [x, y], [x, y] - hi[:2]))
                assert np.linalg.norm(gap) > 0.4, (n, gap)
            # The two boot placements and weight transfer stay within the bench.
            u, w = np.mgrid[x - 0.4 : x + 0.4 : 0.04, y - 0.4 : y + 0.4 : 0.04]
            assert not ground(u, w).any()
    if date == "sim":
        assert "service" not in box
        lo, hi = box["barrier"]
        print("space around barrier", lo[1] - 3.9, 6.55 - hi[1])
        assert 0.75 < lo[1] - 3.9 < 0.85
        assert 6.55 - hi[1] > 1.4
    # Both open faces and the pavement section terminate on the same datum.
    assert abs(box["section"][0][2] + 1.24) < 1 / 65535


if __name__ == "__main__":
    check(Path(sys.argv[1]), scene, ground, SITES, clearance)
