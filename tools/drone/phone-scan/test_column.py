import json
import shutil
from pathlib import Path

import owner
import pytest


def test_prism_includes_origin_displacement_and_top(tmp_path):
    for site in ["homes", "factory", "ranch"]:
        sub = tmp_path / (site + "-1")
        sub.mkdir()
        (sub / "ticks.jsonl").write_text(json.dumps({"truth":[2,0.032,-5]}))
        (sub / "sweeps.txt").write_text("1 2.033 0.048 -5.002 0.13 0.06 0.3 0 0 0 0.54 0.501 0.54 1.32\n2 2 0 -5 0.13 0.06 0.3 0 0 0 2 2 2 0.001\n")
    assert owner.limits(tmp_path) == dict.fromkeys(["homes","factory","ranch"],[0.58,1.84])


def test_empty_trace_cannot_set_an_owner_volume(tmp_path):
    with pytest.raises(ValueError):
        owner.limits(tmp_path)


def test_owner_experiment_uses_only_temporary_copies(tmp_path):
    base = Path("apps/ios/Modules/DroneExplore/Sources/DroneExplore")
    files=[base/"Volume.swift",base/"Explorer.swift",Path("tools/drone/e2e/Sources/Sortie/Loss.swift")]
    copies=[]
    for src in files:
        dst = tmp_path/("Compare" if src.name=="Loss.swift" else "DroneExplore")/src.name
        dst.parent.mkdir(exist_ok=True)
        shutil.copy(src,dst)
        copies.append(dst)
    owner.stage(tmp_path)
    for src,dst in zip(files,copies):
        assert src.read_bytes() != dst.read_bytes()
        assert "simulatedConsent" not in src.read_text()
    assert "confirmation?.encloses" in copies[0].read_text()
    assert "self.within(k.centre.flat)" in copies[0].read_text()
    assert 'env["TEST_CONFIRMED"] == "yes"' in copies[2].read_text()


def test_full_prism_counts_faces_and_excludes_floor():
    from column_report import requested
    row = [0,0,0.032,0,0,0,0,0,0,0,0.16,0.16,0.16,1.32]
    assert requested(row,[0,0.032,0]) == (range(-1,2),range(1,10),range(-1,2))
    with pytest.raises(ValueError):
        requested(row[:-1]+[0.001],[0,0.032,0])


def test_column_cannot_grant_a_missing_or_wider_request(tmp_path):
    d = tmp_path / "homes-1"
    d.mkdir()
    (d/"ticks.jsonl").write_text(json.dumps({"truth":[2,0.032,-5]}))
    (d/"sweeps.txt").write_text("1 2.033 0.048 -5.002 0.13 0.06 0.3 0 0 0 0.54 0.501 0.54 1.32\n2 2 0 -5 0.13 0.06 0.3 0 0 0 2 2 2 1.32\n")
    (tmp_path / "homes-2").mkdir()
    (tmp_path / "homes-2/sweeps.txt").touch()
    sizes = owner.requests(tmp_path)
    assert sizes == {"homes-1":[0.58,1.84]}


def test_unrelated_alarm_and_incomplete_placements_are_not_successes(tmp_path):
    import inspection_report
    p = tmp_path / 'trial'
    line = "reviewAlarm true lamp 7 homes 1 0.5 35 34 9 8 true 0.72 0.59 0.028\n"
    p.write_text(line)
    rows = inspection_report.read(p)
    assert rows[0].hits == 8 and rows[0].alarms == 9
    with pytest.raises(ValueError):
        inspection_report.summary(rows)
    p.write_text(line*2)
    with pytest.raises(ValueError):
        inspection_report.read(p)
