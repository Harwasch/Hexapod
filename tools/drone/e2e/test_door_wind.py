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
