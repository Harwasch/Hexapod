from base64 import b64encode

import numpy as np


def cells():
    return np.mgrid[0:120, 0:130] * 0.1 + 0.05


def encode(z, closed, sites):
    return {
        "sites": [list(q) for q in sites],
        "height": b64encode(np.rint(z * 1000).astype("<i2").tobytes()).decode(),
        "closed": b64encode(closed.astype("u1").tobytes()).decode(),
    }
