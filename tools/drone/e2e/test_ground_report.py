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
