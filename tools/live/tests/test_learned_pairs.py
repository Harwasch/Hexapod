import numpy as np
import pytest

from sim.learned_pairs import checked, spatial


def test_learned_matcher_requires_both_exact_source_and_weights(tmp_path):
    for name in ("lightglue.py", "sift_lightglue.pth"):
        (tmp_path / name).write_bytes(b"incorrect")
        with pytest.raises(ValueError):
            checked(tmp_path, name)


def test_response_ranking_does_not_spend_every_slot_on_a_single_texture():
    pts = np.array([[1, 5], [2, 6], [4, 3], [114, 12], [125, 110], [7, 111]])
    ids = spatial(pts, np.arange(6)[::-1], (128, 128), 4)
    assert set(ids) == {0, 3, 4, 5}
