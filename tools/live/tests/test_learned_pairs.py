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


def test_exact_aliked_artifacts_required(tmp_path):
    for name in ("aliked.py", "utils.py", "aliked-n16.pth", "aliked_lightglue.pth"):
        (tmp_path / name).write_bytes(b"unknown")
        with pytest.raises(ValueError):
            checked(tmp_path, name)


def test_duplicate_observations_do_not_enlarge_query_support():
    from sim.learned_pairs import extent

    corner = np.array([[0, 0], [320, 0], [0, 180], [320, 180]], float)
    assert extent([corner, corner.copy()]) == (4, 25.0)
    assert extent([]) == (0, 0.0)


def test_same_length_source_substitution_is_rejected(tmp_path):
    from sim.learned_pairs import FILES

    name = "aliked.py"
    (tmp_path / name).write_bytes(bytes(FILES[name][0]))
    with pytest.raises(ValueError, match="digest"):
        checked(tmp_path, name)


def test_five_pixel_matching_excludes_behind_camera_and_boundary():
    from sim.learned_pairs import correct

    truth = np.array([0, 0, 0, 0, 0, 0, 1.0])
    world = np.array([[0, 0, -1], [0, 0, -1], [0, 0, 1]])
    for name, cx, cy in [("xyz-114", 319.5, 179.5), ("visits7093-2", 323.5, 176.5)]:
        uv = np.array([[cx + 4.99, cy], [cx + 5, cy], [cx, cy]])
        assert np.array_equal(correct(name, world, uv, truth), uv[:1])


def test_no_frozen_queries_in_development_grid():
    from sim.learned_pairs import DEVELOPMENT
    from sim.placement import cases, final_cases

    assert len(set(DEVELOPMENT)) == len(DEVELOPMENT) == 14
    assert not set(DEVELOPMENT).intersection(cases() + final_cases())


def test_paired_observations_must_still_pass_geometry(monkeypatch):
    from register import automatic
    from register.diagnostics import Trace

    rng = np.random.default_rng(551)
    uv = rng.uniform([0, 0], [640, 360], (60, 2))
    # Perfect correspondences but confined to a plane.
    xyz = np.c_[(uv - [319.5, 179.5]) / 200, np.full(60, 2.0)]
    view = automatic.View(xyz, np.empty((60, 0)), paired=uv)
    monkeypatch.setattr(automatic, "sift", lambda *_: (uv, np.empty((60, 128))))
    with Trace(30) as trace:
        result = automatic.locate(
            [view],
            np.zeros((360, 640), np.uint8),
            strategy=automatic.Strategy(tapo=True, chance=True),
        )
    assert result["registration"] == "lost"
    assert any(s["gate"] == "photo" and s["values"]["matches"] == 60 for s in trace.steps)
    assert any(s["gate"] == "spread" for s in trace.steps)
