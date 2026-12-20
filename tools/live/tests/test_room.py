import json
from pathlib import Path

import numpy as np

from hub.config import generate
from protocol import Packet
from sim.room import BASE, FIXED, export, path, render, world


def test_room(tmp_path: Path) -> None:
    events = json.loads(Path("sim/timeline.json").read_text())
    assert world(0, events) == BASE
    assert world(9, events) != BASE
    assert len(world(15, events)) > len(BASE) == len(world(21, events))
    export(tmp_path / "truth.json", events)
    rgb, depth = render(BASE, path(0), 360)
    assert rgb.shape == (360, 640, 3) and np.count_nonzero(depth) > 0
    assert not np.array_equal(rgb, render(BASE, FIXED[0], 360)[0])
    packet = BASE[0].mesh(5, 12, "add")
    assert Packet.decode(packet.encode()).indices == packet.indices
    result = generate(Path("hub/sensors.json"), tmp_path, 8900, True)
    assert result[0]["simulated"] and "pose" not in result[0]
    assert list(FIXED[0]) not in result[0]["registration"]["candidates"]
    config = json.loads((tmp_path / "go2rtc.json").read_text())
    assert all(s.startswith("exec:") for s in config["streams"].values())
