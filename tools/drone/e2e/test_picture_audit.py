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
