import numpy as np

from register.check import calibration, solve
from register.solve import Estimate, errors
from sim.room import FIXED, look
from sim.tapo import DIST, FX, FY, SIZE, baseline, burst, seeds, sensor_image


def test_two_mounts():
    mesh = baseline()
    rng = np.random.default_rng(403)
    for i, fixed in enumerate(FIXED):
        truth = np.array(fixed)
        mount = np.array(look(((3.05 if not i else -3.05), 2.4, 2.45)))
        spec = {
            "resolution": list(SIZE),
            "intrinsics": [FX, FY, 319.5, 179.5],
            "distortion": DIST.tolist(),
            "candidates": [p.tolist() for p in seeds(mount)],
        }
        frames = burst(sensor_image(mesh, truth), rng)
        actual = solve(mesh, frames, spec, None)
        assert actual["registration"] == "registered" and actual["residualPx"] > 0
        cm, deg = errors(np.array(actual["pose"]), truth)
        assert cm < 2 and deg < 0.5
        assert solve(mesh, [np.zeros_like(frames[0])] * 3, spec, truth)["registration"] == "lost"
        assert calibration(Estimate(mount, 0.4, 400), truth, spec)["registration"] == "drift"
