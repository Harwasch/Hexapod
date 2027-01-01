import json
import os
import subprocess
import sys

import compare
import pytest
from losses import analyze

A = "1e0c87890"
G = "33d75cde3"
GROUND = "829b2b1cb"
BASE = "70fe4e803"


def stage(root, guard, tracker, explorer):
    for module, ref in [
        ("DroneKit", guard),
        ("DroneTrack", tracker),
        ("DroneExplore", explorer),
    ]:
        compare.sources(root, module, compare.revision(ref))


@pytest.mark.parametrize("tracker", [BASE, "cd010040e", GROUND])
def test_registered_overlay_keeps_the_selected_tracker_and_guard(tmp_path, tracker):
    stage(tmp_path, A, tracker, G)
    tracker_file = tmp_path / "DroneTrack/Tracker.swift"
    guard = tmp_path / "DroneKit/FlightGuard.swift"
    cpp = tmp_path / "CTracking/Tracking.cpp"
    header = tmp_path / "CTracking/include/CTracking.h"
    expected = [file.read_bytes() for file in (tracker_file, guard, cpp)]
    original = header.read_text()
    flags = compare.wire(tmp_path, compare.revision(GROUND))
    assert "-DSORTIE_GROUND" in flags and "-DSORTIE_ROUTE" in flags
    assert expected == [file.read_bytes() for file in (tracker_file, guard, cpp)]
    assert header.read_text().count("DTGround dt_ground(") == 1
    assert (
        "RegisteredGround"
        in (tmp_path / "DroneKit/RegisteredLanding.swift").read_text()
    )
    assert "func observe(" in (tmp_path / "DroneTrack/LandingCheck.swift").read_text()
    if tracker != GROUND:
        assert original[: original.rindex("#ifdef __cplusplus")] in header.read_text()
    # The next control in the same staged directory receives no residue.
    stage(tmp_path, BASE, BASE, "2db0eaff8")
    assert not compare.wire(tmp_path, None)
    assert not (tmp_path / "DroneKit/RegisteredLanding.swift").exists()
    assert "dt_ground(" not in header.read_text()


def test_unsupported_picture_ref_never_falls_back_to_map_only(tmp_path):
    stage(tmp_path, BASE, BASE, G)
    with pytest.raises(ValueError, match="guard"):
        compare.wire(tmp_path, compare.revision(GROUND))
    stage(tmp_path, A, BASE, G)
    assert "-DSORTIE_ROUTE" in compare.wire(tmp_path, None)
    with pytest.raises(ValueError, match="ground"):
        compare.wire(tmp_path, compare.revision(BASE))


def test_ground_rgb_is_the_same_hevc_delivery(tmp_path):
    pytest.importorskip("av")
    records = []
    for i, options in enumerate([[], ["--ground-rgb"]]):
        path = tmp_path / f"{i}.hevc"
        output = subprocess.run(
            [sys.executable, compare.HERE / "codec.py", "-", *options],
            input=bytes([32, 89, 123]) * (480 * 270),
            env=dict(os.environ, SORTIE_ARCHIVE=str(path)),
            check=True,
            capture_output=True,
        ).stdout
        records.append((path.read_bytes(), output))
    plain, rgb = records
    assert plain[0] == rgb[0] and rgb[1].startswith(plain[1])
    assert len(rgb[1]) == len(plain[1]) + 480 * 270 * 3


def test_required_picture_mode_is_checked_even_on_watchdog_ticks(tmp_path):
    rows = [
        {
            "i": i,
            "time": 0.25 + i * 0.05,
            "truth": [0, 1, 0],
            "flight": "flying",
            "lock": True,
            "mapOnly": False,
            "carriedProof": i == 2,
        }
        for i in range(3)
    ]
    rows[0].update(
        groundCheck="matched",
        homeLegs=2,
        n=1,
        stamp=0.2,
        routeStamp=0.2,
        viewTime=0.2,
        twiceSeen=64,
        proofSince=0.1,
    )
    path = tmp_path / "ticks.jsonl"

    def inspect():
        path.write_text("".join(json.dumps(t) + "\n" for t in rows))
        return analyze(tmp_path, required=True)

    assert inspect().ground == {"ticks": 3, "views": 1, "carried": 1, "routes": 1}
    rows[1]["mapOnly"] = True
    with pytest.raises(ValueError, match="disconnected"):
        inspect()
    del rows[1]["mapOnly"]
    with pytest.raises(ValueError, match="disconnected"):
        inspect()
    rows[1]["mapOnly"] = False
    for key, wrong in [
        ("routeStamp", 0.1),
        ("twiceSeen", 63),
        ("proofSince", 0.3),
        ("viewTime", 0.15),
        ("n", None),
    ]:
        saved = rows[0][key]
        rows[0][key] = wrong
        with pytest.raises(ValueError):
            inspect()
        rows[0][key] = saved


def test_scripted_owner_requires_the_opening_capable_explorer(tmp_path):
    stage(tmp_path, A, BASE, G)
    with pytest.raises(ValueError, match="OpeningSurvey"):
        compare.openings(tmp_path, compare.revision(G))
