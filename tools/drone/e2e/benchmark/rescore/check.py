"""Run with check_replay.sh against a clean archive and empty cache."""

import argparse
import json
import os
import subprocess
import time
from pathlib import Path

import losses
import rescore


def run(binary, n, folder=None, room=False):
    data = {
        "seed": n,
        "layout": n % 8,
        "launch": [0, 0.06, 0],
        "thresholdZ": losses.room_boundary(n, n),
        "doorX": {1: 0, 2: -1.2, 3: 0, 5: 0, 6: 1.1}.get(n),
        "roomOnly": room,
        "legacyRoom": room,
        "extra": [],
        "cameras": [rescore.pose([x, 1.3, 0], 0, -0.6) for x in (-0.65, 0.65)],
    }
    if folder:
        folder.mkdir(exist_ok=True)
        data.update(folder=str(folder), cache=str(Path.cwd() / "shared"))
    start = time.monotonic()
    output = subprocess.check_output(
        [binary],
        input=json.dumps(data).encode(),
        env=dict(os.environ, SWIFT_DETERMINISTIC_HASHING="1"),
    )
    print(n, folder, round(time.monotonic() - start, 3), flush=True)
    return output


def check(binary, n, room=False):
    expected = run(binary, n, room=room)
    flight = json.loads(expected)["flight"]
    assert flight["room"]["surface"]["seen"] > 0
    assert ("home" not in flight) == room
    folder = Path.cwd() / ("room" if room else "home") / f"homes-{n}"
    folder.parent.mkdir(exist_ok=True)
    assert run(binary, n, folder, room) == expected
    (saved,) = folder.glob("*.mask")
    assert saved.name.startswith("reachable-v1-room-") == room
    modified = saved.stat().st_mtime_ns
    assert run(binary, n, folder, room) == expected
    assert modified == saved.stat().st_mtime_ns
    saved.unlink()
    assert run(binary, n, folder, room) == expected
    assert saved.read_bytes() == (Path("shared") / saved.name).read_bytes()
    saved.write_bytes(b"incomplete")
    assert run(binary, n, folder, room) == expected
    assert saved.read_bytes() == (Path("shared") / saved.name).read_bytes()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--clipped", action="store_true")
    args = parser.parse_args()
    replay = rescore.build(Path.cwd() / "clean")
    for plan in (1, 4):
        check(replay, plan)
    if args.clipped:
        for plan in range(1, 9):
            check(replay, plan, room=True)
