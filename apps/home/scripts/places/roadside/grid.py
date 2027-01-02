"""Centimetres on the service bench and millimetres vertically, including the shallow grade."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import json

import numpy as np
from grade import INLET, ROAD, foot, ground
from shared.grid import cells, encode
from work import SITES


def survey():
    y, x = cells()
    z = ground(x, y)
    dy, dx = np.gradient(z, 0.1)
    closed = np.where(y < ROAD, 1, np.where(np.hypot(dx, dy) > 0.32, 2, 0))
    closed[(y >= 10.9) | (x < 0.2) | (x > 12.8)] = 3
    for a, b in [(2.48, 9.49), (8.56, 10.49)]:
        closed[np.hypot(x - a, y - b) < 0.54] = 4
    closed[(abs(x - INLET[0]) < 1.26) & (y > 5.36) & (y < 9.12)] = 4
    return encode(z, closed, [foot(u, v).tolist() for u, v in SITES])


if __name__ == "__main__":
    Path(sys.argv[1]).write_text(json.dumps(survey(), indent=2) + "\n")
