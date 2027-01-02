"""Sample exact bed triangles at 10 cm, retaining the whole closed opposite bank."""

import json
import sys
from base64 import b64encode
from pathlib import Path

import numpy as np

from fieldwork import SITES
from valley import WATER, ground


def survey():
    y, x = np.mgrid[0:120, 0:130] * 0.1 + 0.05
    z = ground(x, y)
    dz, dx = np.gradient(z, 0.1)
    steep = np.hypot(dz, dx) > 0.32
    closed = np.where(
        np.rint(z * 1000) <= WATER * 1000,
        1,
        np.where(
            steep,
            2,
            np.where((abs(z) > 0.000001) | (x < 0.78) | (x > 12.42) | (y < 0.43), 3, 0),
        ),
    )
    for a, b in ((4.12, 3.16), (10.5, 4.74)):
        closed[np.hypot(x - a, y - b) < 0.18] = 4
    return {
        "sites": [list(q) for q in SITES],
        "height": b64encode(np.rint(z * 1000).astype("<i2").tobytes()).decode(),
        "closed": b64encode(closed.astype("u1").tobytes()).decode(),
    }


if __name__ == "__main__":
    Path(sys.argv[1]).write_text(json.dumps(survey(), indent=2) + "\n")
