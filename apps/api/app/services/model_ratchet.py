"""Pure scoring policy. API and isolated judge ship identical copies, checked in tests."""

import math
from collections.abc import Mapping, Sequence
from statistics import fmean, stdev
from typing import Any, NamedTuple


class Assessment(NamedTuple):
    before: dict[str, float]
    score: dict[str, float]
    comparison: dict[str, dict[str, float | str]]

    @property
    def improved(self) -> bool:
        verdicts = {row["verdict"] for row in self.comparison.values()}
        return "gain" in verdicts and "regression" not in verdicts


def assess(samples: Sequence[Mapping[str, Any]], held: Sequence[str]) -> Assessment:
    """Pair by camera to remove between-view difficulty from the uncertainty.

    One standard error allows ordinary sampling variation on a non-winning metric.
    Require a gain beyond two SEs to make promotion harder than a tie. These are
    engineering bands, not confidence guarantees for correlated camera poses.
    The absolute spread between two reference means floors both bands. With only
    one camera there is no sample variance estimate, so only repeats set the bands.
    """
    if not held or len(set(held)) != len(held) or [row["ref"] for row in samples] != list(held):
        raise ValueError("Expected one ordered sample per held camera")
    before, score = {}, {}
    comparison: dict[str, dict[str, float | str]] = {}
    for key, direction in (("psnr", 1), ("lpips", -1), ("depthMm", -1)):
        before[key] = fmean(row["before"][key] for row in samples)
        score[key] = fmean(row["score"][key] for row in samples)
        spread = abs(fmean(row["repeat"][key] for row in samples) - before[key])
        deltas = [row["score"][key] - row["before"][key] for row in samples]
        gain = direction * (score[key] - before[key])
        if not all(math.isfinite(x) for x in (gain, spread, *deltas)):
            raise ValueError("Nonfinite metric")
        se = stdev(deltas) / math.sqrt(len(deltas)) if len(deltas) > 1 else 0.0
        noise, threshold = max(spread, se), max(spread, 2 * se)
        if not math.isfinite(threshold):
            raise ValueError("Nonfinite noise")
        comparison[key] = {
            "repeatSpread": spread,
            "pairedSe": se,
            "noise": noise,
            "gainThreshold": threshold,
            "verdict": "regression" if gain < -noise else "gain" if gain > threshold else "within",
        }
    return Assessment(before, score, comparison)
