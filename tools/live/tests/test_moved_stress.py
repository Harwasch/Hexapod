"""Check the measuring instrument with development scenes only."""

import math

import numpy as np
import pytest

from sim.moved_day import END, HOUR, background, calendar
from sim.moved_stream import SCENARIOS, Room, Stream
from sim.moved_stress import DEV_SEED, score


def test_split_and_controls():
    targets = [s for s in SCENARIOS if not s.startswith("jitter")]
    assert len(targets) + targets.count("pair") == 20
    jitter = Room(DEV_SEED, 1, "jitter-turn")
    item = jitter.items[0]
    assert math.dist(item.start[:3], item.end[:3]) < 0.035
    counts, _ = score(jitter, [(2, {"livePose": {"key": "seat_6"}, "pose": item.end})])
    assert counts["targets"] == 0 and counts["extra"] == 1


def test_first_receipt_counts_per_key_and_does_not_hide_misses():
    room = Room(DEV_SEED, 3, "pair")
    a, b = room.items

    def packet(item):
        return {
            "livePose": {"key": item.model["id"].removeprefix("agent:model:")},
            "pose": item.end,
        }

    counts, _ = score(room, [(5.01, packet(a)), (1, packet(a))])
    assert counts["late"] == counts["extra"] == counts["abstain"] == 1
    assert counts["correct"] == 0
    bad = list(b.end)
    bad[0] += 0.051
    counts, errors = score(room, [(5, packet(a)), (2, dict(packet(b), pose=bad))])
    assert counts["outside"] == counts["correct"] == 1 and len(errors) == 2
    assert errors[1][1] == pytest.approx(5.1)


def test_changing_frames_and_night():
    room = Room(DEV_SEED, 1, "square-turn")
    a = room.items[0]
    assert a.start[:3] == a.end[:3]
    assert a.start[3:] != a.end[3:]
    assert not np.array_equal(room.before, room.draw(-1))
    stream = Stream(DEV_SEED + 1)
    rgb = stream.sample(room.before, 0, False)
    assert rgb.shape == (360, 640, 3)
    assert not np.array_equal(rgb, stream.sample(room.before, 0.1, False))
    night = stream.sample(room.before, 0.2, True)
    assert np.abs(night[:, :, 0].astype(float) - night[:, :, 2]).mean() < 5
    assert stream.frames == 3 and stream.bits > 0


def test_traffic_clock_and_disturbances():
    events = calendar(DEV_SEED)
    assert END == 24 * HOUR
    assert 0 < min(events) < max(events) < END
    actors = {e.kind for batch in events.values() for e in batch}
    assert actors == {"walk", "tv", "curtain", "pet", "build", "lights"}
    room = Room(DEV_SEED, 2, "static")
    day, ir = background(room, 12 * 3600, False, [])
    assert not ir
    assert background(room, 0, False, [])[1]
    assert not np.array_equal(day, background(room, 14 * 3600, False, [])[0])


def test_fixture_delivers_real_worker_updates_to_the_viewer():
    import shutil
    import subprocess
    from pathlib import Path

    from change.worker import delta, instant
    from sim.moved_stress import VIEWER, receive

    if (
        not shutil.which("node")
        or not (Path(__file__).resolve().parents[3] / "apps/web/node_modules/zustand").exists()
    ):
        pytest.skip("requires web dependencies and Node")

    room = Room(DEV_SEED, 3, "pair")
    with subprocess.Popen(
        ["node", "--experimental-strip-types", "--input-type=module", "-e", VIEWER],
        cwd=Path(__file__).resolve().parents[3] / "apps/web",
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as viewer:
        receive(
            viewer, models=[dict(i.model, createdAt=instant(0)) for i in room.items], packets=[]
        )
        for version, item in enumerate(room.items, 2):
            key = item.model["id"].removeprefix("agent:model:")
            packet = delta(
                {
                    "op": "upsert",
                    "element": {
                        "id": "live-object:" + key,
                        "layer": "live-objects",
                        "pose": item.end,
                        "livePose": {"key": key, "state": "moved", "elementVersion": 1},
                    },
                },
                {"version": version, "createdAt": instant(100), "effectiveAt": instant(100)},
            )
            rows = receive(viewer, packets=[packet])
            assert len(rows) == 1 and rows[0]["pose"] == item.end
