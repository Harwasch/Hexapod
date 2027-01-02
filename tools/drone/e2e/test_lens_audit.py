import math

import pytest

from lens_audit import parameters, R, KINDS, next_errors


def test_corner_budget_is_shared_including_the_aligned_mix():
    for kind in KINDS:
        for px in [.5, .99, 1, 8]:
            zoom, x, y, pull = parameters(kind, px)
            # Back-project the farthest pixel centre through the perturbed optics.
            radial = R / (1 + pull * (R / 264)**2)
            assert R - (radial - math.hypot(x, y)) / zoom == pytest.approx(px)
            if kind == "mix":
                assert pull and x and y and zoom > 1


def test_threshold_refines_only_below_first_observed_overrun():
    assert next_errors({.5: 0, .99: 0, 1: 0, 2: 0, 4: 1}) == [3]
    assert next_errors({.5: 1, 1: 0}) == [.25]
