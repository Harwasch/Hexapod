import json

import pytest

from charge_replay import verify


def test_replay_compares_every_field_including_land():
    saved = [dict(i=0, action="none"), dict(i=1, action="land", reason="blocked", time=8.05)]
    replay = [row | {"charge": {"blind": 0.2}} for row in saved]

    def compare(rows):
        return verify([json.dumps(r).encode() for r in saved], map(json.dumps, rows))

    assert compare(replay)[:2] == (2, 8.05)
    assert compare([r | {"positionWarning": "position easier than real"} for r in replay]) == compare(replay)
    for bad in [saved, replay[:1], [replay[0] | {"extra": 1}, replay[1]],
                [replay[0], replay[1] | {"time": 8.0}]]:
        with pytest.raises(ValueError):
            compare(bad)
