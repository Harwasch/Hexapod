import json
import subprocess

import batch
import ceiling_matrix
import ceilings
import ends
import exits
import losses
import people_matrix
import pytest
import thin


def crashed(folder, code=-6):
    """A complete flight whose process died after the last file was written."""
    folder.mkdir(parents=True)
    (folder / "ticks.jsonl").write_text("{}\n")
    (folder / "outcome.json").write_text('{"tracker": "DroneTracker", "launch": 1}')
    exits.record(folder, code)
    return folder


def test_fly_keeps_the_code_of_a_pilot_that_dies_after_its_outcome(
    tmp_path, monkeypatch
):
    def launch(cmd, **kw):
        (cmd[3] / "outcome.json").write_text("{}")
        return subprocess.CompletedProcess(cmd, -6)

    monkeypatch.setattr(batch.subprocess, "run", launch)
    plain = batch.fly(tmp_path, "home:1", 5)
    assert exits.code(plain) == -6
    tour = batch.fly(tmp_path, "home:2", 5, ceiling="tour")
    assert exits.code(tour) == -6 and ceilings.WARNING in (tour / "exit").read_text()
    with pytest.raises(ValueError, match="code -6"):
        exits.check(tour)


def test_clean_and_unrecorded_endings_are_told_apart(tmp_path):
    clean = crashed(tmp_path / "home-1", 0)
    old = crashed(tmp_path / "home-2", 0)
    (old / "exit").unlink()
    assert exits.split([clean, old]) == ([clean, old], [])
    text = "\n".join(exits.tables([clean, old]))
    assert "Exit code not recorded: home-2" in text and "INVALID" not in text


def test_every_summary_marks_the_crashed_flight_invalid(tmp_path, monkeypatch):
    home = crashed(tmp_path / "home-1")
    (tmp_path / "refs.json").write_text("{}")
    assert batch.report(tmp_path, ["home:1"], 0.5)
    summary = (tmp_path / "summary.md").read_text()
    assert "home-1 · INVALID · pilot ended with code -6" in summary
    assert "SAFETY FAIL home-1" in summary

    with pytest.raises(SystemExit):
        losses.replay(tmp_path, enforce=True)
    assert "INVALID" in (tmp_path / "losses.md").read_text()
    assert "INVALID" in ends.replay(tmp_path)

    assert ceilings.report(tmp_path, ["home:1"], "tour")
    assert "INVALID" in (tmp_path / "ceiling.md").read_text()
    row = json.loads((tmp_path / "ceiling-report.json").read_text())[0]
    assert "invalid" in row and "coarse" not in row

    assert thin.report(tmp_path)
    text = (tmp_path / "thin-clearance.md").read_text()
    assert "INVALID" in text and "Across 0 flights" in text

    for name in ("ticks.jsonl", "outcome.json", "exit"):
        target = tmp_path / "people/child/home-1" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((home / name).read_bytes())
    (target.parent / "encounter.json").write_text("{}")  # from an earlier report
    assert people_matrix.baseline(tmp_path / "people", ["child"], ["home:1"])
    text = (tmp_path / "people/baseline.md").read_text()
    assert "| 0/1 |" in text and "INVALID" in text


def test_a_tour_never_continues_from_a_crashed_battery(tmp_path):
    folder = crashed(tmp_path / "tour/home-1")
    (folder / "outcome.json").write_text(
        json.dumps(
            {
                "tourEnd": "battery return",
                "landed": True,
                "contact": False,
                "remaining": 30,
                "landingError": 0,
                "tourVisited": 3,
            }
        )
    )
    assert ceiling_matrix.continue_tours(tmp_path, ["home:1"], None)
    assert not (tmp_path / "tour-2").exists()


@pytest.mark.parametrize("status", [124, 137, -15])
def test_stopped_flight_has_no_safety_or_localization_verdict(tmp_path, status):
    home = crashed(tmp_path / "home-1", status)
    (tmp_path / "refs.json").write_text("{}")
    assert batch.report(tmp_path, ["home:1"], 0.5)
    summary = (tmp_path / "summary.md").read_text()
    assert "NO RESULT" in summary and "SAFETY INCOMPLETE" in summary
    assert "LOCALIZATION INCOMPLETE" in summary
    assert exits.split([home]) == ([], [home])
