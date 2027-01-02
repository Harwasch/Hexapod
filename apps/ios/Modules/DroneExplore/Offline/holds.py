"""Measure depth and tracking over matched attempts and all flying ticks."""

import math
from pathlib import Path


def measure(path: Path, ticks, identity):
    readings = {}
    capture = {}
    attempts = []
    active = None
    with (path / "worker.log").open() as stream:
        for row in stream:
            if row.startswith("ROOM_DEPTH "):
                _, i, when, count, _ = row.split()
                capture[int(i)] = float(when)
                readings[int(i)] = int(count)
            if row.startswith("ROOM_BASE "):
                _, t, why, _speed, x, y, z, *_ = row.split()
                if why == "start":
                    assert active is None
                    active = float(t)
                else:
                    assert active is not None
                    attempts.append((active, float(t), why, f"{x} {y} {z}"))
                    active = None
    if active is not None:
        attempts.append((active, ticks[-1]["time"], "open", ""))
    attempts.append((ticks[0]["time"], ticks[-1]["time"], "flight", ""))
    for start, end, result, key in attempts:
        data = [
            a
            for a in ticks[:-1]
            if start - 1e-6 <= a["time"] < end - 1e-6 and a["flight"] == "flying"
        ]
        if not data:
            continue
        # Error compares simultaneous exposure truth with the matching estimate.
        errors = sorted(a["error"] for a in data if a.get("error") is not None)
        elapsed = len(data) / 20
        positive = sum(readings.get(a["i"], 0) for a in data)
        # The first two seconds may still pair with the approach.
        # Compare equal initial windows in addition to elapsed rates.
        common = min(elapsed, 4.0)
        first = sum(
            readings.get(a["i"], 0) for a in data if a["time"] < start + common - 1e-6
        )
        fresh = sum(
            readings.get(a["i"], 0) for a in data if capture.get(a["i"], 0) > start + 2
        )
        yield dict(
            **identity,
            start=round(start, 2),
            end=round(end, 2),
            seconds=elapsed,
            result=result,
            target=key,
            positive=positive,
            rate=round(positive / elapsed, 1),
            first4_per_s=round(first / common, 1) if elapsed >= 4 else "",
            fresh_per_s=round(fresh / (elapsed - 2), 1) if elapsed > 2 else "",
            residual_cm=round(100 * math.dist(data[0]["truth"], data[-1]["truth"]), 1),
            span_cm=round(
                100 * max(math.dist(a["truth"], data[0]["truth"]) for a in data), 1
            ),
            lock_pct=round(sum(a["lock"] for a in data) / len(data) * 100, 2),
            low_s=sum(a["confidence"] < 0.75 for a in data) / 20,
            paired=len(errors),
            p95_cm=round(100 * errors[math.ceil(0.95 * len(errors)) - 1], 2)
            if errors
            else "",
            stale_s=sum(a["reason"] == "stale" for a in data) / 20,
            blocked_s=sum(a["reason"] == "blocked" for a in data) / 20,
        )
