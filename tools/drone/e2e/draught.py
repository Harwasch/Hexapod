"""Residual motion in the simulator, never a wind cue for the pilot."""

import math
import re

SIMULATOR = "3f4271e3e3086a43776aed91a5fb77d3f17a43ff"
NUMBER = r"[0-9]+(?:\.[0-9]+)?"


def check(simulator):
    from compare import source

    if b"public var residual: ResidualDraught?" not in source(
        simulator, "DroneKit/Sources/Simulated/World.swift"
    ):
        raise ValueError("Use --simulator " + SIMULATOR[:9] + " for --draught")


def parse(value, start=None, direction=None):
    if value in (None, "off"):
        if start is not None or direction is not None:
            raise ValueError("Choose --draught before setting start or direction")
        return None
    result = {}
    if match := re.fullmatch(rf"steady:({NUMBER})(?:@(wall|-?{NUMBER}))?", value):
        speed, heading = match.groups()
        if heading is not None:
            if direction is not None:
                raise ValueError("Specify the draught direction once")
            direction = heading
    elif match := re.fullmatch(rf"gust:({NUMBER}):({NUMBER})@({NUMBER})", value):
        if start is not None:
            raise ValueError("Specify gust start only after @")
        speed, duration, onset = match.groups()
        start = float(onset)
        result["gust"] = float(duration)
    elif match := re.fullmatch(rf"sway:({NUMBER}):({NUMBER})", value):
        speed, period = match.groups()
        result["period"] = float(period)
    else:
        raise ValueError(
            "Expected steady:SPEED[@DEGREES|wall], gust:SPEED:SECONDS@START or sway:SPEED:PERIOD"
        )
    if direction not in (None, "wall"):
        if not re.fullmatch(rf"-?{NUMBER}", direction):
            raise ValueError("Expected wall or degrees")
        result["degrees"] = float(direction)
    result.update(speed=float(speed) / 100, start=0 if start is None else start)
    if (
        not all(math.isfinite(v) for v in result.values())
        or not 0 < result["speed"] <= 0.45
        or result["start"] < 0
        or abs(result.get("degrees", 0)) > 360
        or result.get("gust", 1) <= 0
        or result.get("period", 1) < 0.1
    ):
        raise ValueError("Invalid draught. Limit 45 cm/s, period at least 0.1 s")
    return result
