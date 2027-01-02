import json

import batch
import ceilings
import exits
import position_notice as notice
import wall_mode


def test_warning_follows_every_printed_table_and_saved_record(tmp_path, capsys):
    data = "| Setup |\n|---|\n| Real |\n\n## Second\n\n| Battery |\n|---|\n| Home |"
    text = wall_mode.label(data, "own")
    assert text.count("position easier than real") == 2
    assert notice.markdown(text) == text
    folder = tmp_path / "home-1"
    folder.mkdir()
    (tmp_path / "refs.json").write_text("{}")
    exits.record(folder, 124)
    for file, run in [("summary.md", lambda: batch.report(tmp_path, ["home:1"], .5)),
                      ("ceiling.md", lambda: ceilings.report(tmp_path, ["home:1"], "distance"))]:
        run()
        assert notice.WARNING in (tmp_path / file).read_text()
        assert notice.WARNING in capsys.readouterr().out
    assert json.loads((tmp_path / "ceiling-report.json").read_text())[0]["positionWarning"] == notice.WARNING


def test_swift_and_native_records_share_the_reporting_notice():
    from pathlib import Path

    root = Path(__file__).parent
    swift = root / "Sources/Sortie"
    assert notice.WARNING in (swift / "World.swift").read_text()
    assert notice.WARNING in (root / "metre/observe.cpp").read_text()
    for name in ("Direction", "Loss", "Metre", "MetrePath", "PadStudy", "Paths", "RouteTrace", "Sortie", "Survey"):
        assert "positionWarning = PositionNotice.warning" in (swift / f"{name}.swift").read_text()
    assert (root / "benchmark/Places.swift").read_text().count("PositionNotice.warning") == 2
