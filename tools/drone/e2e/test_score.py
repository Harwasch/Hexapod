import math

import pytest
from score import score


def rows():
    return [
        {
            "id": str(i),
            "index": i,
            "body": {"position": [i, 0, 0]},
            "flight": phase,
            "contact": False,
            "record": True,
            "landingError": 0,
            "coarse": 0,
            "close": 0,
            "surface": 0,
            "fault": "",
        }
        for i, phase in enumerate(["flying", "landing", "grounded"])
    ]


def sample(i):
    return {
        "id": str(i),
        "time": i,
        "reason": "stale",
        "body": {"position": [1, 0, 0]},
        "bound": 0.5,
    }


def test_error_uses_exposure_and_counts_missing_separately():
    result = score(rows(), [sample(0), {"id": "2", "time": 3, "reason": "landed"}])
    assert result["missing"] == result["unusable"] == result["exceeded"] == 1
    assert result["landed"] and result["worstRatio"] == 2


@pytest.mark.parametrize("bound", [math.nan, math.inf, -1, 0])
def test_bad_bound(bound):
    with pytest.raises(ValueError):
        score(rows(), [sample(0) | {"bound": bound}])


@pytest.mark.parametrize(
    "samples",
    [
        [],
        [sample(1), sample(0)],
        [sample(0), sample(0)],
        [sample(0) | {"time": math.nan}],
    ],
)
def test_bad_log(samples):
    with pytest.raises(ValueError):
        score(rows(), samples)


def test_ground_is_not_touchdown():
    result = score([rows()[-1]], [sample(2)])
    assert not result["launched"] and not result["landed"]
