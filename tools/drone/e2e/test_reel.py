import pytest


def test_replay_counts_saved_frames_only_on_delivery(tmp_path):
    pytest.importorskip("av")
    from reel import Replay

    (tmp_path / "journey.json").write_text('{"pictures":1}')
    (tmp_path / "scene.json").write_text("{}")
    (tmp_path / "events.jsonl").write_text(
        '{"n":0,"time":0.25}\n{"time":0.25,"cells":[]}\n'
    )
    (tmp_path / "poses.jsonl").write_text('{"n":0}\n')
    ticks = tmp_path / "ticks.jsonl"
    ticks.write_text('{"time":0.25}\n{"time":0.35,"n":0}\n')
    assert Replay(tmp_path).registered == [0.35]
    ticks.write_text('{"time":0.25}\n')
    with pytest.raises(ValueError, match="Missing tracker"):
        Replay(tmp_path)
