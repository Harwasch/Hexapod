import json

import pytest

from factory_trace import summary


def test_trace_requires_complete_frames_and_separates_calls_from_measurements(tmp_path):
    (tmp_path / "exit").write_text("124")
    with pytest.raises(ValueError, match="NO RESULT"):
        summary(tmp_path)
    (tmp_path / "exit").write_text("0")
    (tmp_path / "result.json").write_text(json.dumps(dict(
        site="factory", keys=1, treatment="base", start="Face nearby texture", all={"locks": 0})))
    row = dict(submitted=True, grounded=True, packetGap=.07, overlap=.5)
    (tmp_path / "frames.jsonl").write_text((json.dumps(row) + "\n") * 100)
    scan = ("@key 70 35 40\n@visible 0 18 4 33 23 35\n@candidates 0\n"
            "@centres 0\n@start 2 0 0 17 0 0 0 0\n")
    live = "@live 151 9 1 1\n@exit 0 no-supported-fit\n"
    path = tmp_path / "trace.log"
    path.write_text(scan + live * 99)
    with pytest.raises(ValueError, match="Missing frame"):
        summary(tmp_path)
    path.write_text(scan + live * 100)
    result = summary(tmp_path)
    assert result["positionWarning"] == "position easier than real"
    assert result["inRange"] == 33 and result["inside"] == 23 and result["energy"] == 18
    assert result["calls"]["@pad"] == 0 and result["bestDirect"] == [9, 9, 9]
