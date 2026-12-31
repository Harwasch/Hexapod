import itertools
import math

import pytest
from refusals import air_summary, breakdown, compare_table, refusals, report


def frame():
    return {
        "n": 0,
        "time": 0.25,
        "reason": "blocked",
        "flight": "flying",
        "cause": "guard",
        "fix": {"lock": True},
        "velocity": [0, 0, 1],
        "turn": 0,
        "phase": "explore",
        "refusal": {
            "measured": {"flight": "flying"},
            "conditions": ["visual direction", "FC direction"],
            "owner": "request",
            "request": "move",
            "position": [0, 1, 0],
            "age": 0.1,
            "sweeps": [
                {
                    "unit": [0, 0, 1],
                    "half": [0.3, 0.2, 0.3],
                    "limit": 0.25,
                    "proved": 0.25,
                }
            ],
            "options": {
                "rays": [
                    [x / math.hypot(*v) for x in v]
                    for v in itertools.product((-1, 0, 1), repeat=3)
                    if any(v)
                ],
                "starts": [[0], [0], [0]],
                "spatial": [[0], [0], []],
                "full": [[0], [], []],
                "hover": True,
                "conflicts": False,
            },
        },
        "depth": {"time": 0.31, "samples": 10, "bound": 0.1, "integrated": True},
        "air": {
            "cells": [10] * 4,
            "open": [8] * 4,
            "spin": [9] * 4,
            "retained": [7] * 4,
        },
    }


def test_overlap_is_not_double_counted(tmp_path):
    data = [frame()]
    tally = breakdown(data)
    assert tally["visual direction"] == "1 · 100.0% · 0.1 s"
    assert tally["FC direction"] == "0 · 0.0% · 0.0 s"
    assert tally["Starts on lattice alone"] == "1"
    assert tally["Starts toward requested motion"] == "0"
    data[0]["velocity"] = [0, 0, -1]
    assert breakdown(data)["Starts toward requested motion"] == "1"
    assert tally["0.25 m · map / start / full"] == "1 / 1 / 0"
    assert tally["Other · FC direction (including overlaps)"] == "1"
    assert tally["Depth · arrived / integrated"] == "1 / 1"
    assert tally["Depth · unstamped in / out"] == "1 / 0"
    assert "0.029 spin · 0.004 new · 0.008 lost" in tally["Front"]
    report(tmp_path, data, lambda *_: "decoded-00000.png")
    text = (tmp_path / "refusals.md").read_text()
    assert (
        text.count("decoded-00000.png") == 1
        and "visual direction, FC direction" in text
    )
    assert "| visual direction | request | move | 1 | 0 |" in compare_table(
        data, [{"n": 0, "cause": "usable"}]
    )


@pytest.mark.parametrize(
    "invalid",
    [
        "nonfinite",
        "range",
        "noProbe",
        "order",
        "full",
        "unlocked",
        "unattributed",
        "missing",
        "repeated",
        "omitted",
    ],
)
def test_no_rates_from_broken_geometry(invalid):
    r = frame()
    f = r["refusal"]
    o = f["options"]
    if invalid == "nonfinite":
        f["age"] = math.nan
    if invalid == "range":
        f["sweeps"][0]["proved"] = 0.3
    if invalid == "noProbe":
        o["spatial"].pop()
    if invalid == "order":
        r["n"] = 2
    if invalid == "full":
        o["full"][0] = [1]
    if invalid == "unlocked":
        r["fix"]["lock"] = False
    if invalid == "unattributed":
        o["starts"] = [[], [], []]
        o["full"] = [[], [], []]
    if invalid == "repeated":
        o["rays"][0] = o["rays"][1]
    if invalid == "omitted":
        o["rays"][0] = [math.sin(0.4), math.cos(0.4), 0]
    if invalid == "missing":
        del r["refusal"]
    with pytest.raises(ValueError):
        refusals([r])


def test_incompatible_initial_volume():
    r = frame()
    r["air"]["retained"][0] = 0
    with pytest.raises(ValueError):
        air_summary([r])
