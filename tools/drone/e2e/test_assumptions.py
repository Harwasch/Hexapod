import hashlib
import json
from pathlib import Path

import pytest

import assumptions
import batch
import compare
import truth
import wall_mode


def test_inventory_and_generated_table():
    rows = assumptions.inventory()
    assert assumptions.embedded() == assumptions.NATIVE.read_text()
    assert assumptions.render(rows) == assumptions.TABLE.read_text()
    bench = (assumptions.TABLE.parent / "BENCH.md").read_text()
    for key, r in rows.items():
        assert r["source"] == "guess" or r["source"].startswith(("published https://", "measured "))
        assert f"`{r['bench']}`" in bench
        assert r["note"] and r["unit"] and r["location"] and r["guard"]
        assert r["worse"] == ("higher" if r["worst"] > r["best"] else "lower" if r["worst"] < r["best"] else "fixed")
    assert rows["wind"]["worst"] == rows["climb_draught"]["worst"] == 0.45
    assert rows["closed_room"]["value"] < 0.45


def test_one_input_and_recorded_hash(tmp_path):
    path = tmp_path / "flight.json"
    defaults = assumptions.settings()
    assert defaults["sha256"] == hashlib.sha256(assumptions.FILE.read_bytes()).hexdigest()
    for key, row in assumptions.inventory().items():
        if row["worse"] == "fixed":
            continue
        override = {key: row["worst"]}
        path.write_text(json.dumps(override))
        changed = assumptions.settings(path)
        assert changed["values"] == defaults["values"] | override
        assert changed["overrides"] == override
        assert changed["sha256"] == defaults["sha256"]
    for value in [{"mass": 161}, {"mystery": 0}, {"camera_ms": -1}, {"white": 0}, {"video_hz": 7}, {"wind": True}]:
        path.write_text(json.dumps(value))
        with pytest.raises(ValueError):
            assumptions.settings(path)


def test_join_changes_only_simulation(tmp_path):
    compare.sources(tmp_path, "DroneSimulated", wall_mode.SIMULATOR)
    compare.sources(tmp_path, "DroneKit", compare.revision("1d917cd54"))
    compare.aircraft(tmp_path)
    protected = [*list((tmp_path / "DroneKit").rglob("*.swift")), tmp_path / "DroneSimulated/World.swift"]
    snapshot = {file: file.read_bytes() for file in protected}
    truth.install(tmp_path)
    assert snapshot == {file: file.read_bytes() for file in protected}
    sim = tmp_path / "DroneSimulated"
    assert 'Trial.value("brake")' in (sim / "SimulatedDrone.swift").read_text()
    assert 'Trial.value("reading_delay")' in (sim / "Readings.swift").read_text()
    assert 'Trial.value("spin_scale")' in (sim / "Spin.swift").read_text()


def test_never_relabel_finished_battery(tmp_path):
    (tmp_path / "refs.json").write_text(json.dumps({"S": wall_mode.SIMULATOR}))
    home = tmp_path / "homes-1"
    home.mkdir()
    (home / "outcome.json").write_text("{}")
    path = tmp_path / "truth.json"
    path.write_text('{"wind":0.45}')
    with pytest.raises(ValueError, match="fresh directory"):
        batch.fly(tmp_path, "homes:1", 30, inputs=path)


def test_full_residual_default_and_historical_mode(tmp_path):
    rows = assumptions.inventory()
    assert rows["closed_room"]["value"] == 0.12
    assert rows["closed_room"]["source"] == "guess"
    assert rows["landing_residual"]["value"] == rows["landing_residual"]["worst"] == 1
    assert rows["landing_residual"]["best"] == 0
    path = tmp_path / "trial"
    path.write_text('{"legacy_air":1,"wind":0.45}')
    assert assumptions.settings(path)["overrides"]["legacy_air"] == 1
    for options in ({"legacy_air": 0.1}, {"legacy_air": 1, "gusts": 1},
                    {"wind_after_hover": 2}, {"landing_residual": 1.1}):
        path.write_text(json.dumps(options))
        with pytest.raises(ValueError):
            assumptions.settings(path)
