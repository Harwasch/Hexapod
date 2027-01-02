"""The remaining works and well are permanent exclusions."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import json

import numpy as np
from grade import LINE, WELL, ground
from shared.grid import cells, encode


def survey():
    y, x = cells()
    z = ground(x, y)
    closed = np.where((y < 3.8) | (y > 6.9) | (x < 0.6) | (x > 12.4), 1, 0)
    closed[(np.abs(x - WELL[0]) < 0.81) & (np.abs(y - WELL[1]) < 0.79)] = 2
    closed[(np.abs(y - LINE) < 0.52) & (np.abs(x - 5.17) < 1.94)] = 3
    return encode(z, closed, [])


if __name__ == "__main__":
    Path(sys.argv[1]).write_text(json.dumps(survey()) + "\n")
