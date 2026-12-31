from ground_report import errors, load


def test_ground_refusals_do_not_count_as_positive_detections(tmp_path):
    rows = [
        dict(hazard="1", matched="1", clear="0"),
        dict(hazard="1", matched="0", clear="0"),
        dict(hazard="0", matched="1", clear="0"),
    ]
    assert errors(rows, "clear") == "0/2 | 1/1"
    assert errors(rows, "matched") == "1/2 | 0/1"
    path = tmp_path / "unseen.csv"
    path.write_text("split,floor,height,object,hazard\nunseen,wood,2.0,wire2,1\n")
    try:
        load(path, "unseen")
    except ValueError as error:
        assert "Incomplete" in str(error)
    else:
        raise AssertionError("Accepted an incomplete cohort")


def test_diagnostic_never_promotes_an_archived_refusal():
    import pytest
    from ground_causes import reconcile

    replay = dict(matched="1", clear="1")
    old = dict(seed="old", matched="0", clear="0", height="2.0", error="0",
               rms="6", worst="8", peak="26", bias="5.52", broad="2.39")
    row = reconcile(replay, old)
    assert row["clear"] == "0" and row["failure"] == "8"
    with pytest.raises(ValueError):
        reconcile(replay, dict(old, bias="4"))
