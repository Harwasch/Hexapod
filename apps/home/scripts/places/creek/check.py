import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np
from build import scene
from fieldwork import SITES
from shared.check import check
from valley import WATER, ground


def clearance(date, box, parts, v, group, m):
    from shared.geometry import K

    # The two people follow this strip of flat ground and kneel by the guard.
    if date in ("jul", "dec"):
        u, w = np.mgrid[6.44:11.36:0.04, 1.59:2.13:0.04]
        assert not ground(u, w).any()
        for n, (a, b) in box.items():
            if n in scene.movable and n != "barrow":
                assert b[0] < 6.4 or a[0] > 11.44 or a[1] > 2.13 or b[1] < 1.59, n
        # The empty end of the wheelbarrow handles projects beyond the feet.
        # Check the actual rails and legs at foot height in the walking lane.
        cart = next(p for p in parts if p["name"] == "barrow")
        q = v[np.unique(group(cart))] / K
        # Maximum turning reach from the carrier's last mark, in metres.
        toe = 11.07 + np.hypot(0.202, 0.162 + 0.061 + 0.202 * np.sin(0.132))
        assert not np.any(
            (q[:, 0] < toe) & (q[:, 1] > 1.59) & (q[:, 1] < 2.13) & (q[:, 2] < 0.18)
        )
        for n, kind, (x, y, z) in m.sites:
            if kind in ("tube", "willow", "mulefat", "cotton"):
                assert x < 6.3 or x > 11.6 or y < 1.42 or y > 2.3, (n, kind, x, y)
    if date == "dec":
        for sign in (-1, 1):
            # Rotate both feet by the wader's heading, with the body raised
            # 5 cm above its local origin and the feet 27 cm below that origin.
            a = 0.15
            floor = ground(
                7.45 + sign * (0.027 * np.cos(a) - 0.056 * np.sin(a)),
                4.42 + sign * (0.027 * np.sin(a) + 0.056 * np.cos(a)),
            )
            assert WATER - 0.22 <= floor < WATER


if __name__ == "__main__":
    check(Path(sys.argv[1]), scene, ground, SITES, clearance)
