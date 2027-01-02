import door_wind as wind
import pytest


def test_fixed_inputs_and_isolation():
    rows = list(wind.cases())
    assert len(rows) == 8 * 3 * 3 * 2
    assert len({wind.name(r) for r in rows}) == len(rows)
    assert {r["seed"] for r in rows} == {1, 4}
    assert {r["rise"] for r in rows} == {0, .5, 2}


def test_missed_manoeuvre_and_stopped_flight_never_count(tmp_path):
    row = next(wind.cases())
    assert "NO RESULT" in wind.result(tmp_path, row)
    assert wind.qualified(row, None) is False
    with pytest.raises(ValueError):
        wind.qualified(row, {"phase": "turn"})


def test_join_supplies_the_selected_guards_own_simulated_climb_duration(tmp_path):
    import compare

    sim = tmp_path / "DroneSimulated"
    kit = tmp_path / "DroneKit"
    sim.mkdir()
    kit.mkdir()
    (sim / "HomePlans.swift").touch()
    world = sim / "World.swift"
    source = compare.source("f302b3e0a", "DroneKit/Sources/Simulated/World.swift")
    world.write_bytes(source)
    for guard in ("81e0b7f2a", "533e4627a"):
        (kit / "Drone.swift").write_bytes(compare.source(guard, "DroneKit/Sources/DroneKit/Drone.swift"))
        compare.climb_duration(tmp_path, guard)
        if guard == "81e0b7f2a":
            assert world.read_bytes() == source
        else:
            assert world.read_bytes() == source.replace(
                b"takeOffExcursion: 1.32)", b"takeOffExcursion: 1.32, takeOffSeconds: 2.3)")
