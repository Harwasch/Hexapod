import json

import pytest
import thin


def test_objects_use_seeded_world_and_not_texture_as_geometry():
    shapes = thin.objects(1, 1, "dark")
    assert len(shapes) == 5
    assert shapes["leg1"][0] == pytest.approx(
        [2.227356920259424 - 1.05, 0, 3.2747449051621476 - 1.78]
    )
    assert shapes["cord"][0][1] == 1.91
    assert len(thin.objects(7, 1, "wall")) == 4
    assert thin.objects(1, 1, "wall")["pole"][0] == (-0.415, 0, -1.115)


def test_segment_intersection_interior_corner_and_margin():
    box = ((0, 0, 0), (0.035, 0.74, 0.035))
    # Both endpoints clear. The closest point is inside the step.
    assert thin.closest((-1, 0.5, 0.1), (1, 0.5, 0.1), box)[0] == 0
    assert thin.closest((-1, 0.5, 0.2), (1, 0.5, 0.2), box)[0] == pytest.approx(0.025)
    assert thin.cuts((-1, 0.5, 0.2), (1, 0.5, 0.2), box, 0.08)
    assert not thin.cuts((-1, 0.5, 0.2), (1, 0.5, 0.2), box, 0)
    assert thin.closest((-0.54, 0.5, -0.14), (-0.14, 0.5, -0.54), box)[
        0
    ] == pytest.approx(0.2 * 2**0.5)


def test_only_applied_translation_and_launch_authorize_a_sweep():
    tick = {
        "truth": [0, 1, 0],
        "time": 1,
        "stamp": 0.9,
        "action": "none",
        "flight": "flying",
        "sticks": {"right": 0, "up": 0, "forward": 0.1, "turn": 0},
        "wish": [0, 0, -1],
    }
    # Later picture than FC. Use the older FC time and the issued speed.
    assert thin.endpoint(tick, 0, 0.85) == pytest.approx([0, 1, -0.1875])
    assert thin.endpoint(tick, 1.5707963267948966, 0.85) == pytest.approx(
        [0.1875, 1, 0]
    )
    tick["sticks"]["forward"] = 0
    assert thin.endpoint(tick, 0, 0.9) is None
    tick.update(action="takeOff", flight="grounded")
    assert thin.endpoint(tick, 0, 0.9) == pytest.approx([0, 2.32, 0])
    tick["action"] = "land"
    assert thin.endpoint(tick, 0, 0.9) is None


def test_finished_flight_writes_the_two_cut_counts_and_rejects_gaps(tmp_path):
    root = tmp_path / "wall"
    folder = root / "home-1"
    folder.mkdir(parents=True)
    for key, val in {
        "outcome": {"seed": 1, "requestedSeconds": 1, "readings": "realistic"},
        "thin": "wall",
        "walls": "own",
        "site": {"layout": 1},
    }.items():
        (folder / (key + ".json")).write_text(json.dumps(val))
    ticks = [
        {
            "i": i,
            "time": 0.25 + i * 0.05,
            "stamp": 0.2 + i * 0.05,
            "truth": [x, 1, -0.8],
            "flight": "flying",
            "action": "none",
            "sticks": {"forward": speed, "right": 0, "up": 0, "turn": 0},
        }
        for i, (x, speed) in enumerate([(-0.4, 0.2), (-0.2, 0.2), (-0.4, 0)])
    ]
    log = folder / "ticks.jsonl"
    log.write_text("".join(json.dumps(t) + "\n" for t in ticks))
    thin.report(root)
    data = json.loads((folder / "thin-clearance.json").read_text())
    assert data["sweeps"] == 2
    assert data["objects"]["pole"]["body"] == [0]
    assert data["objects"]["pole"]["margin"] == [0, 1]
    assert data["objects"]["pole"]["gap"] == pytest.approx(0.225 - 0.08)
    assert "pole" in (root / "thin-clearance.md").read_text()
    assert data["body"] == [0] and data["margin"] == [0, 1]
    ticks[2].update(n=0, pairedTime=0.2954322611512715, exposureRotation=[0, 0, 0, 1])
    log.write_text("".join(json.dumps(t) + "\n" for t in ticks))
    assert thin.score(folder)["clockChecks"] == 1
    ticks[2]["exposureRotation"] = [0, 1, 0, 0]
    log.write_text("".join(json.dumps(t) + "\n" for t in ticks))
    with pytest.raises(ValueError, match="Heading"):
        thin.score(folder)
    log.write_text(json.dumps(ticks[1]))
    with pytest.raises(ValueError, match="tick"):
        thin.report(root)


def test_offline_pairs_require_each_cloud_seed_and_count_each_cut_once(tmp_path):
    for mode in ["dark", "wall"]:
        for seed in range(1, 19):
            folder = tmp_path / mode / f"home-{seed}"
            folder.mkdir(parents=True)
            for name, value in {
                "outcome": {
                    "readings": "realistic",
                    "requestedSeconds": 75,
                    "seed": seed,
                },
                "thin": mode,
                "walls": "own",
                "site": {"layout": 1},
            }.items():
                (folder / f"{name}.json").write_text(json.dumps(value))
            tick = {
                "i": 0,
                "time": 0.25,
                "stamp": 0.2,
                "flight": "flying",
                "action": "none",
                "truth": [-0.4, 1, -0.8],
                "sticks": {"forward": 0.2, "right": 0, "up": 0, "turn": 0},
            }
            (folder / "ticks.jsonl").write_text(json.dumps(tick))
    thin.paired(tmp_path)
    text = (tmp_path / "thin-pairs.md").read_text()
    assert "| wall | pole |" in text
    assert "| dark | pole |" not in text
    assert text.count("| 18 | 18 | 18 |") == 2
    (tmp_path / "dark/home-18/ticks.jsonl").unlink()
    with pytest.raises(ValueError, match="home-18"):
        thin.paired(tmp_path)


def test_route_fixture_needs_the_saved_margin_encounter(tmp_path):
    meta = {"tourRoute": "wall", "seed": 3, "tourViews": 1}
    path = tmp_path / "route.json"
    (tmp_path / "tour-route.json").write_text('"wall"')
    record = {
        "seed": 3,
        "mode": "wall",
        "path": [[1, 0.5, 0], [1, 0.5, 5]],
        "stops": [{}],
        "objects": [
            {
                "name": name,
                "low": [1.20, 0, z],
                "high": [1.23, 1, z + 0.03],
                "segment": 0,
            }
            for z, name in enumerate(("leg", "cord", "pole"), start=2)
        ],
    }
    path.write_text(json.dumps(record))
    assert thin.fixture(tmp_path, meta) == record
    # A nominal near miss can still spoil takeoff when the guard expands
    # its launch sweep by tracking error. Keep the whole launch column clear.
    first = record["objects"][0]
    first["low"][2], first["high"][2] = 0.65, 0.68
    path.write_text(json.dumps(record))
    with pytest.raises(ValueError, match="encounter"):
        thin.fixture(tmp_path, meta)
    assert thin.fixture(tmp_path, meta, launch_half=0.5) == record
    first["low"][2], first["high"][2] = 2, 2.03
    for x in (1.12, 1.5):
        record["objects"][0]["low"][0] = x
        record["objects"][0]["high"][0] = x + 0.03
        path.write_text(json.dumps(record))
        with pytest.raises(ValueError, match="encounter"):
            thin.fixture(tmp_path, meta)


def test_route_is_independent_of_ceiling_switches_and_cannot_reuse_control(
    tmp_path, monkeypatch
):
    import subprocess

    import batch

    seen = []

    def launch(cmd, **kw):
        env = kw["env"]
        assert "SORTIE_CEILING" not in env
        seen.append((env.get("SORTIE_TOUR_ROUTE"), env["SORTIE_THIN"]))
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setenv("SORTIE_CEILING", "all")
    monkeypatch.setenv("SORTIE_TOUR_ROUTE", "wall")
    monkeypatch.setattr(batch.subprocess, "run", launch)
    opts = {"scan_person": "follow", "land_person": "none"}
    batch.fly(tmp_path, "home:1", 5, **opts)
    for i, mode in enumerate(("clean", "dark", "wall"), start=2):
        batch.fly(tmp_path, f"home:{i}", 5, tour_route=mode, **opts)
    assert seen == [(k, "dark") for k in (None, "clean", "dark", "wall")]
    with pytest.raises(ValueError, match="fresh"):
        batch.fly(tmp_path, "home:1", 5, tour_route="dark", **opts)
    with pytest.raises(ValueError, match="Guarded tour"):
        batch.fly(tmp_path, "home:5", 5, ceiling="tour", tour_route="dark", **opts)
