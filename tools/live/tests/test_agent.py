"""Geometry helpers available to the builder. No publication or model client."""

from dataclasses import replace

import numpy as np

from agent.geometry import Frame
from agent.shell import extract
from sim.room import BASE, Box


def packets(boxes):
    return [b.mesh(i, 0, "add") for i, b in enumerate(boxes)]


def test_shell_void():
    room = [BASE[0], replace(BASE[0], center=(0, 3, 0))]
    for x in (-2, 2):
        room.append(Box("wall", (x, 1.5, -2), (3, 3, 0.04), 0))
    room.append(Box("lintel", (0, 2.65, -2), (1, 0.7, 0.04), 0))
    shell = extract(packets(room), [])
    assert {s.name for s in shell} == {"floor", "ceiling", "opening", "wall"}
    gap = next(s for s in shell if s.name == "opening")
    assert abs(gap.part.center[0]) < 0.25
    assert not any(
        s.name == "wall" and abs(s.part.center[0]) < s.part.size[0] / 2 and s.part.center[1] < 2
        for s in shell
    )


def test_depth_only_and_missing_depth():
    f = Frame(
        "id",
        (0, 2, 0, -(2**-0.5), 0, 0, 2**-0.5),
        (50, 50, 40, 30),
        np.zeros((60, 80, 3), np.uint8),
        np.full((60, 80), 3000),
    )
    f.depth[:4] = 0
    surface = extract([], [f])[0]
    assert surface.name == "floor"
    assert np.isclose(surface.part.center[1], -1)
    assert extract([], []) == []
