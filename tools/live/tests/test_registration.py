import numpy as np

from register.check import calibration, solve
from register.solve import Estimate, errors
from sim.room import FIXED, look
from sim.tapo import DIST, FX, FY, SIZE, baseline, burst, reconstruction, seeds, sensor_image


def test_two_mounts():
    mesh = reconstruction()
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
        frames = burst(sensor_image(baseline(), truth), rng)
        actual = solve(mesh, frames, spec, None)
        assert actual["registration"] == "registered" and actual["residualPx"] > 0
        cm, deg = errors(np.array(actual["pose"]), truth)
        assert cm < 2 and deg < 0.5
        assert solve(mesh, [np.zeros_like(frames[0])] * 3, spec, truth)["registration"] == "lost"
        assert calibration(Estimate(mount, 0.4, 400), truth, spec)["registration"] == "drift"


def test_independent_survey():
    import cv2

    from register.markers import CODES, compare

    # Three fronto-parallel sheets at different depths under a known pinhole.
    frame = np.full((360, 640), 255, np.uint8)
    survey = {}
    for i, (u, v, z) in enumerate(((50, 80, 1.5), (250, 200, 2.5), (475, 60, 2.0))):
        frame[v : v + 72, u : u + 72] = cv2.aruco.generateImageMarker(CODES, i, 72)
        survey[str(i)] = [
            [(u + x - 320) * z / 400, -(v + y - 180) * z / 400, -z]
            for x, y in ((-0.5, -0.5), (71.5, -0.5), (71.5, 71.5), (-0.5, 71.5))
        ]
    cal = {
        "intrinsics": [400, 400, 320, 180],
        "resolution": [640, 360],
        "pose": [0, 0, 0, 0, 0, 0, 1],
        "registration": "registered",
    }
    cm, deg, _ = compare(frame, survey, cal)
    assert cm < 2 and deg < 0.5
    cal["pose"][0] = 0.05
    assert compare(frame, survey, cal)[0] > 2


async def test_mesh_publishes_only_the_pose_accepted_by_the_api(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock, MagicMock, Mock

    import pytest

    from register import check

    client = MagicMock()
    monkeypatch.setattr(check.aiohttp, "ClientSession", lambda **_: client)
    http = client.__aenter__.return_value = MagicMock()
    http.get.return_value.__aenter__.return_value = Mock(json=AsyncMock(return_value=[]))
    saved = [1, 2, 3, 0, 0, 0, 1]
    response = http.put.return_value.__aenter__.return_value = Mock()
    response.json = AsyncMock(
        return_value={"registration": "registered", "method": "manual", "pose": saved}
    )
    monkeypatch.setattr(check.Mesh, "load", Mock())
    monkeypatch.setattr(check, "solve", Mock(return_value={"registration": "lost"}))
    frames = iter((i, np.zeros((10, 10))) for i in range(1, 4))
    publish = Mock(side_effect=asyncio.CancelledError)
    with pytest.raises(asyncio.CancelledError):
        await check.check(
            "local", "desk", {"baseline": "unused"}, lambda: next(frames), publish, simulated=False
        )
    publish.assert_called_once_with(saved)
