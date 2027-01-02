import json

import pytest
import draught_replay as replay


def test_archive_is_two_guards_on_same_128_inputs():
    old = replay.archive()
    assert len(old) == 256
    assert len(set(map(replay.key, old))) == 128
    assert sum("missing" in r for r in old) == 3
    assert len(replay.selected(True)) == 5
    assert len(replay.selected(False)) == 128


def test_resume_pins_every_commit_and_settings(tmp_path):
    replay.pin(tmp_path, {"A": "old", "F": "ours"})
    replay.pin(tmp_path, {"A": "old", "F": "ours"})
    for field in ("A", "F"):
        with pytest.raises(ValueError):
            replay.pin(tmp_path, {"A": "old", "F": "ours"} | {field: "new"})


def test_charges_keep_earlier_gap_and_do_not_invent_position(tmp_path):
    ticks = [dict(charge={"acceptedLaunchGap": .1}, action="none", flight="flying", landing=False),
             dict(charge={"blind": .2}, action="land", flight="flying", landing=True),
             dict(charge={}, action="none", flight="landing", landing=True)]
    (tmp_path / "ticks.jsonl").write_text("".join(json.dumps(t | dict(i=i, time=i, reason="test"))
                                               + "\n" for i, t in enumerate(ticks)))
    decision, = replay.charges(tmp_path)
    assert decision["acceptedLaunchGap"] == .1 and decision["blind"] == .2
    assert decision["estimate"] is None


def test_grounded_is_not_a_clear_flight():
    assert replay.fields(dict(seconds=0)) == "NO LAUNCH"
