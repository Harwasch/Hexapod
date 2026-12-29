import numpy as np

from register import automatic, worker
from sim.patch_probe import run


def test_small_patch_cannot_free_unknown_lens_even_with_joint_support():
    baseline = run(12, 2, automatic.Strategy()).steps
    assert any(s["gate"] == "refined" and s["values"].get("fx", 0) > 1000 for s in baseline)
    strategy = automatic.Strategy(tapo=True, chance=True, pool=True, lens_prior=True)
    steps = run(12, 2, strategy).steps
    fixed = [s["values"] for s in steps if s["gate"] == "refined" and "fx" in s["values"]]
    assert fixed and all(180 <= s["fx"] <= 478 for s in fixed)
    assert any(s["gate"] == "coverage" for s in steps)
    assert not any(s["gate"] == "winner" for s in steps)
    for case in (1, 3):
        steps = run(41, case, strategy).steps
        counts = [s["values"]["inliers"] for s in steps if s["gate"] == "coarse"]
        assert len(counts) >= 42 and max(counts) == 0


def test_distributed_support_can_unlock_lens():
    strategy = automatic.Strategy(tapo=True, chance=True, pool=True, lens_prior=True)
    steps = run(12, 2, strategy, broad=True).steps
    assert any(s["gate"] == "winner" for s in steps)


def test_visit_separation_and_corroboration():
    rows = [
        {"evidenceRefs": [name], "receivedMs": stamp}
        for name, stamp in [("a", 1000), ("a", 4000000), ("a", 2000), ("b", 2000)]
    ]
    ids = worker.visits(rows)
    assert ids[0] == ids[2] and len(set(ids)) == 3
    groups = np.repeat(np.arange(4), 24)
    mask = groups % 2 == 0
    assert not automatic.visit_agreement(ids, groups, mask)
    assert automatic.visit_agreement(ids, groups, groups != 3)
    assert automatic.visit_agreement((0,) * 4, groups, mask)
