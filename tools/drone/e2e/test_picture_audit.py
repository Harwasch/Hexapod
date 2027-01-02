import numpy as np
import picture_audit as audit


def test_constant_frame_is_flat_and_has_no_descriptor_denominator():
    frame = np.full(audit.SHAPE, 110, np.uint8)
    rows = list(audit.measure([frame, frame]))
    assert audit.summary(rows) == [2, 0, 100, 0, 110, 0, 0, 0, None]


def test_retention_uses_pooled_matches_and_a_strict_flat_threshold():
    frame = np.full(audit.SHAPE, 100, np.uint8)
    frame[:, ::2] += 10
    (row,) = audit.measure([frame])
    assert row[1] == 0
    rows = [(*row[:-2], 5, 10), (*row[:-2], 85, 90)]
    assert audit.summary(rows)[-1] == 90


def test_turn_control_keeps_the_source_delivery_schedule():
    from rescore import pose
    from turn_audit import turn

    base = pose([0, 1.25, 0], .04, 0)
    sample = [{"body": base, "camera": base, "time": .25 + i / 10, "n": i, "rawTelemetry": {}, "fix": i % 3}
              for i in range(140)]
    a = list(turn(sample, 6))
    assert [s["fix"] for s in a] == [s["fix"] for s in sample]
    assert a[:41] == sample[:41]
    assert a[41]["camera"] != a[40]["camera"]
    assert sample[41]["rawTelemetry"] == {}


def test_still_stretches_need_adjacent_valid_steps():
    from still_audit import stretches

    step = dict(dt=.1, speed=.04, turn=2)
    for dropout in [dict(speed="nan"), dict(turn="nan"), dict(dt=.2), dict(speed=.2), dict(turn=6)]:
        rows = [step, step | dropout, step, step]
        assert list(stretches(rows, .01, .5)) == [[step, step]]
    assert not list(stretches([step, step], .001, .1))
