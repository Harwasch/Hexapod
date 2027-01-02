import json
import subprocess

import batch
import compare
import pytest
import wall_mode


def test_old_simulator_is_only_a_control():
    compare.check_walls(compare.revision("70fe4e803"), "same")
    with pytest.raises(ValueError, match="--simulator"):
        compare.check_walls(compare.revision("70fe4e803"), "own")
    compare.check_walls(wall_mode.SIMULATOR, "own")


@pytest.mark.parametrize("kind", ["same", "own"])
def test_modes_pass_through_and_never_reuse_the_other_flight(
    tmp_path, monkeypatch, kind
):
    wall_mode.record(tmp_path, kind)
    other = "own" if kind == "same" else "same"
    monkeypatch.setenv("SORTIE_WALLS", other)

    def run(command, **kwargs):
        assert kwargs["env"]["SORTIE_WALLS"] == kind
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(batch.subprocess, "run", run)
    folder = batch.fly(tmp_path, "home:1", 25)
    assert wall_mode.read(folder) == kind
    (folder / "outcome.json").write_text(
        '{"requestedSeconds":25,"readings":"realistic"}'
    )
    assert batch.fly(tmp_path, "home:1", 25) == folder
    with pytest.raises(ValueError, match="different walls"):
        wall_mode.record(tmp_path, other)
    if kind == "own":
        (folder / "walls.json").unlink()
        with pytest.raises(ValueError, match="different walls"):
            batch.fly(tmp_path, "home:1", 25)
        with pytest.raises(ValueError, match="different walls"):
            batch.report(tmp_path, ["home:1"], 0.5)


def test_every_result_row_carries_its_wall_mode_and_links_still_work(tmp_path):
    assert wall_mode.read(tmp_path) == "same"
    (tmp_path / "walls.json").write_text(json.dumps("mystery"))
    with pytest.raises(ValueError):
        wall_mode.read(tmp_path)
    rows = wall_mode.label(
        "# Simulated\n\n| Flight |\n|---|\n| [home](home/log) |\n| second |\n\nSAFETY FAIL",
        "own",
    ).splitlines()
    assert "position easier than real" in rows[2]
    assert rows[4:8] == [
        "| Flight | Walls |",
        "|---| --- |",
        "| [home](home/log) | own |",
        "| second | own |",
    ]
    assert rows[-1] == "SAFETY FAIL · walls own"


def test_delivered_comparison_excludes_blind_and_missing_pictures(tmp_path):
    import walls

    clip = tmp_path / "1-0.y"
    clip.write_bytes(b"".join(bytes([i]) * walls.SIZE for i in (34, 35, 37)))
    stamps = clip.with_suffix(".json")
    stamps.write_text(json.dumps([{"time": i / 10, "i": i} for i in (34, 35, 37)]))
    series = list(walls.pictures(tmp_path, 1, 0))
    assert [(i, raw[0]) for i, raw in series] == [(0, 35), (2, 37)]
    assert walls.stats(series[0][1]) == (35, 0, 0)
    stamps.write_text(json.dumps([{"time": 0, "i": 0}]))
    with pytest.raises(ValueError):
        list(walls.pictures(tmp_path, 1, 0))
    stamps.write_text(json.dumps([{"time": 0, "i": i} for i in (35, 35, 36)]))
    with pytest.raises(ValueError):
        list(walls.pictures(tmp_path, 1, 0))


def test_cold_and_interrupted_keep_all_denominators_and_flag_overruns(tmp_path):
    import walls

    file = tmp_path / "tracker.csv"
    header = "seed,spot,cold,i,lock,error,bound,speed,speedLimit\n"
    rows = "".join(f"1,0,0,{i},1,0,0.1,nan,0.1\n" for i in range(-35, -31))
    rows += "1,0,1,20,0,nan,inf,nan,0.2\n1,0,0,20,1,0.21,0.2,0.11,0.1\n"
    images = {(1, 0, 20): (120, 20, 7, 430, 45, 7, 30, "mirror")}
    file.write_text(header + rows)
    first, pad, over = walls.score(file, images)
    assert first == {(1, 0, 0): 20} and pad == {(1, 0)}
    assert over == {"error": 1, "speed": 1}
    result = walls.report(
        tmp_path,
        dict.fromkeys(wall_mode.MODES, images),
        {("own", "base"): (first, pad, over)},
        1,
    )
    assert result
    assert (
        "| own | base | 1 | 1 | 0 | 1 | 1 | 1 | 1 |"
        in (tmp_path / "summary.md").read_text()
    )
    for invalid in (
        rows + rows,
        rows.replace("0.21", "nan"),
        rows.splitlines()[0] + "\n",
    ):
        file.write_text(header + invalid)
        with pytest.raises(ValueError):
            walls.score(file, images)


def test_corner_strength_gate_checks_full_matrix(tmp_path):
    import walls

    data = {
        mode: {
            (i // 5 + 1, i % 5, 0): (120, 20, 6, 400, 22, 7, 5, "unique")
            for i in range(40)
        }
        for mode in wall_mode.MODES
    }
    assert not walls.report(tmp_path, data, {}, 40)
    data["own"] = dict.fromkeys(data["same"], (120, 20, 6, 421, 22, 7, 5, "unique"))
    assert walls.report(tmp_path, data, {}, 40)


def test_thin_control_is_historical_and_cannot_reuse_a_wall_run(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setenv("SORTIE_THIN", "wall")

    def run(command, **kwargs):
        seen.append(kwargs["env"]["SORTIE_THIN"])
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(batch.subprocess, "run", run)
    folder = batch.fly(tmp_path, "home:1", 10)
    (folder / "thin.json").unlink()
    (folder / "outcome.json").write_text(
        '{"requestedSeconds":10,"readings":"realistic"}'
    )
    batch.fly(tmp_path, "home:1", 10)
    with pytest.raises(ValueError, match="different thin"):
        batch.fly(tmp_path, "home:1", 10, thin="wall")
    other = batch.fly(tmp_path, "home:2", 10, thin="wall")
    assert seen == ["dark", "wall"]
    assert json.loads((other / "thin.json").read_text()) == "wall"
    with pytest.raises(ValueError, match="room"):
        batch.fly(tmp_path, "ranch:1", 10, thin="wall")


def test_thin_cli_requires_a_capable_simulator(tmp_path, monkeypatch):
    for ref, code in [([], 0), (["--simulator", "f302b3e0a"], 2)]:
        args = ["batch.py", str(tmp_path), "home:1", "--thin", "wall", *ref]
        monkeypatch.setattr(batch.sys, "argv", args)
        monkeypatch.setattr(batch, "report", lambda *args: False)
        monkeypatch.setattr(batch, "compile_pilot", lambda *args: None)
        monkeypatch.setattr(batch, "fly", lambda *args, **kwargs: None)
        with pytest.raises(SystemExit) as done:
            batch.main()
        assert done.value.code == code
