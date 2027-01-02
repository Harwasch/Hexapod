import air_trials as air


def test_no_result_for_timeout_even_if_outcome_exists(tmp_path):
    group = list(air.cases(tmp_path, "new", "climb"))
    assert len(group) == 64
    base = group[0][0] / "homes-1"
    base.mkdir(parents=True)
    (base / "outcome.json").write_text('{"contact":false}')
    (base / "exit").write_text("124")
    r = air.result(group[0])
    assert r["missing"] == "timeout"
    assert "contact" not in r and "scores" not in r


def test_through_matrix_changes_only_named_inputs(tmp_path):
    assert air.inputs(12, "climb", 0) == {"wind": 0.12, "wind_after_hover": 0, "gusts": 0}
    assert air.inputs(12, "hover", 1) == {"wind": 0.12, "wind_after_hover": 1, "gusts": 1}
    paths = {case[0] / str(case[-1]) for g in air.GUARDS for s in air.ONSET
             for case in air.cases(tmp_path, g, s)}
    assert len(paths) == 256
