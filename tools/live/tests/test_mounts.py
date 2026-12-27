from sim.mounts import measure, summary


def test_hard_mounts():
    trials = measure()
    summary(trials)
    assert len(trials) == 42
    assert all(t.count == 30 for t in trials)
    # A single phone view previously won with a clipped focal fit, placing
    # this camera 38 cm away despite a better multi-view consensus.
    regression = next(
        t for t in trials if t.condition == "low texture" and t.focal == 340 and t.side == 1
    )
    assert regression.fused.within(10, 2)
    assert sum(t.fused.within(2, 0.5) for t in trials) > sum(
        t.single.within(2, 0.5) for t in trials
    )
    for condition in ("day", "low texture", "IR"):
        group = [t for t in trials if t.condition == condition]
        assert len(group) == 14
        assert sum(t.fused.within(10, 2) for t in group) >= sum(
            t.single.within(10, 2) for t in group
        )


def test_reserved_mount_design_is_disjoint_and_balanced():
    from sim.holdout import ROOMS, layout, mounts
    from sim.mounts import LENSES

    rooms = [r for pair in ROOMS for r in pair]
    assert len(set(rooms)) == 6 and not set(rooms) & {1501, 1502, 1503}
    assert len({layout(r)[7].center for r in rooms}) == len(rooms)
    draws = [m for r in rooms for m in mounts(r)]
    assert len({m.seed for m in draws}) == len({tuple(m.pose) for m in draws}) == 84
    for room in rooms:
        assert [(m.focal, m.side) for m in mounts(room)] == [
            (f, side) for f, _, _ in LENSES for side in (-1, 1)
        ]
