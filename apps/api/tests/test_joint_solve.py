"""Analytic checks only. The frozen wrong-room counterexample lives in sim.joint."""

import io
import math
import struct
from unittest.mock import patch

import numpy as np
import pytest
from PIL import Image

from app.services import joint_check as judge
from app.services import joint_solve as joint
from app.services.relocalize import Array

CENTRES = np.array([[-1.5, 0, 4], [1.5, 0, 4], [0, 1.8, 5]])
POSES = np.array([np.eye(4), np.eye(4)])
LENS = np.array([[960, 960, 960, 540]] * 2)


def shift(metres: float) -> Array:
    pose = np.eye(4)
    pose[0, 3] = metres
    return pose


def observations(n: int) -> judge.Matches:
    points = np.repeat(CENTRES, n, axis=0)
    points[:, :2] += (np.indices((8, 8)).reshape(2, -1).T[np.arange(3 * n) % n] - 3.5) * 0.12
    xyz = np.repeat(points[:, None], 2, axis=1)
    uv = xyz[:, :, :2] / xyz[:, :, 2:] * LENS[:, :2] + LENS[:, 2:]
    return judge.Matches(np.tile([0, 1], (len(points), 1)), uv, xyz[:, :, 2], xyz)


def verdict(
    offset: float = 0,
    *,
    n: int = 64,
    old: float = 1,
    rival: bool = False,
    omit: float = 0,
    contradiction: bool = False,
    group: int = 0,
    bursts: int = 4,
    depth: bool = True,
    bend: float = 0,
    scattered: bool = False,
) -> judge.Verdict:
    tracks = observations(n)
    tracks.camera[:] = np.arange(3 * n)[:, None] % bursts + [0, 4]
    tracks.xyz[:group, 1, 0] += 0.18
    tracks.xyz[:, 1, 0] += bend * ((tracks.camera[:, 1] - 4) / (bursts - 1) - 0.5)
    if scattered:
        tracks.xyz[:6, 1, 0] += np.arange(1, 7) * 0.1
    if not depth:
        tracks.xyz[:, 1] = np.nan
    data = judge.Evidence(
        tracks,
        np.tile(POSES, (4, 1, 1)),
        np.tile(LENS, (4, 1)),
        np.arange(8),
        CENTRES,
        [shift(0.5), shift(0.01)] if rival else [],
        shift(0),
        (shift(0), shift(omit), shift(0)),
        {},
        {},
    )
    overlap = [
        judge.Overlap(
            1 if contradiction and i == 2 else 2,
            3,
            np.column_stack((np.arange(4), np.arange(4), np.zeros(4))),
        )
        for i in range(3)
    ]
    with patch.object(judge, "surfaces", return_value=overlap):
        return judge.check(data, shift(offset), shift(old))


@pytest.mark.parametrize("offset", [0.060, 0.070, 0.080])
def test_same_place_does_not_remove_systematic_error(offset: float) -> None:
    result = verdict(offset)
    assert result.same_place and result.propose
    assert result.shared_bias == "unknown"
    assert all(
        a.displacement_m == pytest.approx(offset) and a.status == judge.NO_DETAIL
        for a in result.areas
    )


def test_upper_bound_and_leave_out_can_each_veto_detail() -> None:
    assert all(
        math.isinf(a.estimate_m) and a.status == judge.NO_DETAIL for a in verdict(bursts=2).areas
    )
    clean = verdict(n=59)
    assert clean.shared_bias == "unknown"
    assert all(a.status == "relative pass" for a in clean.areas)
    assert verdict(omit=0.07).areas[1].status == judge.NO_DETAIL


def test_rival_support_track_count_and_paired_gain_are_separate() -> None:
    assert not verdict(n=13).same_place
    ambiguous = verdict(rival=True)
    assert not ambiguous.same_place and ambiguous.margin <= 0
    assert ambiguous.rival_support == (0, 192)
    unchanged = verdict(old=0)
    assert unchanged.same_place and not unchanged.propose
    assert unchanged.improvement_m == 0
    assert judge.margin(40, 40, 1) < 0


def test_contradiction_and_second_alignment_are_different_vetoes() -> None:
    wrong = verdict(contradiction=True)
    assert not wrong.same_place and wrong.reason == "contradicting region"
    assert all(a.status == judge.NO_DETAIL for a in wrong.areas)
    moved = verdict(group=5)
    assert moved.same_place and moved.areas[0].coherent
    assert moved.areas[0].disagreement == 5 / 64 and moved.areas[0].status == judge.NO_DETAIL
    assert moved.areas[1].status == "relative pass"
    assert all(math.isinf(a.estimate_mm) for a in verdict(depth=False).areas)
    assert judge.margin(7, 0, 1) > 0 > judge.margin(6, 0, 1)


def test_burst_trend_is_not_averaged_away_and_check_is_repeatable() -> None:
    result = verdict(bend=0.08)
    assert result == verdict(bend=0.08)
    for area in result.areas:
        assert area.displacement_m == pytest.approx(0.04)
        assert area.estimate_mm >= 39.99 and area.status == judge.NO_DETAIL


def test_scattered_descriptor_failures_are_reported_without_blocking_good_geometry() -> None:
    area = verdict(scattered=True).areas[0]
    assert area.disagreement == 6 / 64
    assert not area.coherent and area.status == "relative pass"
    assert area.estimate_mm == pytest.approx(0)


def test_surface_check_is_independent_of_descriptor_matches() -> None:
    rng = np.random.default_rng(12)
    image = rng.integers(0, 180, (180, 320), dtype=np.uint8)
    depth = np.full((60, 80), 4.2, np.float32)
    reference = judge.Surface.read(image, depth)
    data = judge.Evidence(
        observations(12), POSES, LENS, np.arange(2), CENTRES, [], shift(0), (), {0: reference}, {}
    )
    for gray, z, reason in (
        (image + 32, depth, ""),
        (rng.permutation(image), depth, "contradicting region"),
        (image, depth * 0.5, "missing surface context"),
    ):
        data.query[1] = judge.Surface.read(gray, z)
        overlap = judge.surfaces(data, shift(0))
        assert all(s.veto == reason for s in overlap)


def test_large_blocks_share_cameras_and_refuse_an_unconnected_component() -> None:
    pairs = observations(64)
    pairs.camera[:] = np.column_stack((np.arange(192) % 48, np.full(192, 80)))
    visits = np.arange(81) // 40
    parts = joint._blocks(pairs.camera, visits)
    assert len(parts) == 2 and sorted(np.concatenate(parts)) == list(range(192))
    assert all(len(np.unique(pairs.camera[part])) <= 80 for part in parts)
    poses = np.tile(np.eye(4), (81, 1, 1))
    poses[-1] = shift(0.2)
    pose, cameras = joint._bundle(
        pairs,
        poses,
        np.tile(LENS[0], (81, 1)),
        np.ones(81, bool),
        visits,
        shift(-0.19),
        math.inf,
    )
    assert pose[0, 3] == pytest.approx(-0.2, abs=1e-4) and len(cameras) == 49
    pairs.camera[parts[1], 1] = 79
    with pytest.raises(ValueError, match="disconnected"):
        joint._blocks(pairs.camera, visits)
    with pytest.raises(ValueError, match="disconnected"):
        joint._blocks(np.array([[0, 79], [40, 80]]), visits)


def test_bundle_and_resection_use_metric_reference_without_query_range() -> None:
    pairs = observations(12)
    pairs.depth[:, 1] = 0
    pairs.xyz[:, 1] = np.nan
    prior = POSES.copy()
    prior[1] = shift(0.6)
    seed = joint._resect(pairs, prior, LENS)[0]
    for _ in range(2):
        pose, cameras = joint._bundle(
            pairs, prior, LENS, np.array([True, False]), np.arange(2), seed, math.inf
        )
        assert np.linalg.norm(pose[:3, 3] - [-0.6, 0, 0]) < 0.02
        assert [i for i, _ in cameras] == [0, 1]
    assert np.array_equal(prior[1], shift(0.6))


def test_inferred_t2kf_keeps_pixels_without_range() -> None:
    image = np.random.default_rng(31).integers(0, 256, (120, 160), dtype=np.uint8)
    jpeg = io.BytesIO()
    Image.fromarray(image).save(jpeg, format="JPEG")
    header = struct.pack("<4sHH4f", b"T2KF", 80, 60, 0.75, 1.0, 0.5, 0.5)
    patch = header + np.full((60, 80), 2000, dtype="<u2").tobytes() + jpeg.getvalue()
    photo = joint.Photo([0, 0, 0, 0, 0, 0, 1], patch, False, False)
    features, k = joint._features(photo, joint.FLIP, False, False)
    assert len(features.uv) and not features.z.any() and np.isnan(features.xyz).all()
    assert k.tolist() == [1440, 1440, 960, 720]


@pytest.mark.parametrize("live", [None, shift(1.2)])
def test_stops_and_invalid_input_preserve_the_exact_fallback(live: Array | None) -> None:
    broken = joint.Photo([0, 0, 0, 0, 0, 0, 1], b"", True, True)
    scans = [[broken] * 4, [broken] * 4]
    for result, reason in [
        (joint.solve(scans, live, deadline=0), "deadline"),
        (joint.solve(scans, live, memory_mb=0), "memory"),
        (joint.solve(scans, live), "invalid observations"),
    ]:
        assert result.placement is live and result.candidate is None and not result.cameras
        assert not result.verdict.propose and result.verdict.reason == reason
