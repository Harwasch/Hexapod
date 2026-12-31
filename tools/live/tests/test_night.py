from unittest.mock import AsyncMock, MagicMock

import cv2
import numpy as np

from link import ms
from register import worker
from register.automatic import locate, reference
from register.burst import Burst
from sim.holdout import capture, layout, mounts, score
from sim.tapo import baseline, scan_frames


def test_night_has_its_own_lens_and_requires_a_fresh_consistent_pose():
    seed = 4001
    room = baseline(seed, boxes=layout(seed))
    mount = next(m for m in mounts(seed) if m.focal == 430)
    refs = [v for frame in scan_frames(room, seed=seed + 1) if (v := reference(frame))]
    colour, ends = capture(room, mount, False)
    day = locate(refs, colour, temporal=ends)
    assert score(mount, day).within(2, 0.5)
    mono, ends = capture(room, mount, True)
    assert not worker.moved(colour, mono, pan_only=True)
    checked = locate(refs, mono, temporal=ends, day_prior=day)
    assert "/confirmed" in checked["method"]
    assert score(mount, checked).within(2, 0.5)
    assert abs(day["intrinsics"][0] - checked["intrinsics"][0]) > 3
    assert not np.allclose(checked["distortion"], day["distortion"])
    shifted = day["pose"].copy()
    shifted[0] += 0.2
    conflict = locate(refs, mono, temporal=ends, day_prior=dict(day, pose=shifted))
    assert conflict["registration"] == "lost" and conflict["quality"] == 0
    assert "disagrees" in conflict["reason"]
    assert locate(refs, np.zeros_like(mono), day_prior=day)["registration"] == "lost"


def test_filter_switch_resets_even_with_identical_luminance():
    burst = Burst()
    colour = np.full((360, 640, 3), [160, 85, 100], np.uint8)
    mono = cv2.cvtColor(colour, cv2.COLOR_RGB2GRAY)
    burst.add(colour, 1)
    assert not burst.monochrome
    burst.add(np.repeat(mono[:, :, None], 3, axis=2), 2)
    assert burst.monochrome and len(burst.frames) == 1
    burst.add(mono, 3)
    assert len(burst.frames) == 2
    burst.add(colour, 4)
    assert not burst.monochrome and len(burst.frames) == 1


async def test_worker_day_anchor_lifecycle(monkeypatch):
    calls = []

    def solve(*args):
        day = args[-1]
        calls.append(day)
        return {
            "registration": "lost" if day else "registered",
            "reason": "disagrees" if day else None,
            "method": "T2/radial",
        }

    monkeypatch.setattr(worker, "locate", solve)
    place = worker.Placement()
    writer = MagicMock(request=AsyncMock(return_value=[]), elements=AsyncMock(return_value=[]))
    roster = [{"kind": "rtsp", "id": "one"}]
    await place.tick(writer, roster)
    image = np.random.default_rng(847).integers(10, 205, (360, 640), np.uint8)
    colour = np.stack([image + 30, image, image], axis=-1)
    start = ms() - 3000
    for i in range(30):
        place.offer("one", colour, start + i * 100)
    await place.tick(writer, roster)
    cal = writer.request.call_args.args[1]
    assert calls == [None] and "/day/fused" in cal["method"]
    roster[0]["calibration"] = dict(cal, version=1)
    for i in range(2):
        place.offer("one", image, start + 3000 + i)
        await place.tick(writer, roster)
        assert calls[-1] == cal
        if not i:
            uncertain = writer.request.call_args.args[1]
            assert uncertain["registration"] == "lost"
            roster[0]["calibration"] = dict(uncertain, version=2)
    # A coherent pan is a new mount. An ambiguous conflict stays unplaced.
    place.offer("one", np.roll(image, 32, axis=1), start + 3010)
    await place.tick(writer, roster)
    assert calls[-1] is None and "one" not in place.daylight
    place.daylight["one"] = (cal, image)
    place.leave("one")
    assert not place.daylight
