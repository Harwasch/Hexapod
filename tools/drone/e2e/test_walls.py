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
    assert rows[2:6] == [
        "| Flight | Walls |",
        "|---| --- |",
        "| [home](home/log) | own |",
        "| second | own |",
    ]
    assert rows[-1] == "SAFETY FAIL · walls own"
