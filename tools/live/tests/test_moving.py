from pathlib import Path
from time import perf_counter

import cv2
import numpy as np
import pytest
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from protocol import Packet
from register.moving import Keyframe, Match, Session, Transform, fit
from register.solve import errors
from sim.room import look
from sim.tapo import baseline, camera_view, scan_frames


def walk(scene, factor):
    start = np.array([1.52, 1.72, 2.21])
    turn = Rotation.from_euler("y", 31, degrees=True)
    frames = []
    for i in range(6):
        pose = np.array(look(start + [-0.32 * i, 0.04 * np.sin(i), -0.08 * i]))
        rgb = camera_view(scene, pose, 440, 0, False)
        local = np.r_[
            factor * turn.inv().apply(pose[:3] - start),
            (turn.inv() * Rotation.from_quat(pose[3:])).as_quat(),
        ]
        # v1.10 sends an unchanged float32 pose in geometry.v1, paired before registration.
        packet = Packet.decode(Packet("pose", i * 500, tuple(local)).encode())
        frames.append(
            Keyframe(
                "browser",
                packet.ms,
                np.array(packet.values),
                rgb,
                np.array([440 / 640, 440 / 360, 0.5, 0.5]),
            )
        )
    return frames, Transform(31, start, 1 / factor)


@pytest.mark.parametrize("factor", [1.1, 0.9])
def test_session_placement(factor, monkeypatch):
    cv2.setNumThreads(1)
    scene = baseline()
    place = scan_frames(scene)
    frames, truth = walk(scene, factor)
    start = perf_counter()
    if factor < 1:
        monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "apps/api"))
        from app.services.relocalize import View  # type: ignore[import-not-found]

        place = [View.read(f.pose.tolist(), f.patch()) for f in place]
    session = Session(place)
    first = None
    for i, frame in enumerate(frames, 1):
        result = session.update([frame])
        if i < 3:
            assert result.state == "not sure"
        if result.transform is None:
            print(i, result.reason)
            continue
        if first is None:
            first = i
            print(f"first {i} frames, {perf_counter() - start:.3f}s including references")
        recovered = result.transform
        cm, yaw = errors(recovered.apply(frames[0].pose), truth.apply(frames[0].pose))
        scale_error = abs(recovered.scale / truth.scale - 1) * 100
        print(
            f"x{factor} {i}: {cm:.3f}cm {yaw:.3f}deg scale={recovered.scale:.5f} error={scale_error:.3f}% score={result.confidence:.3f}"
        )
        assert 0 < result.confidence <= 1
        assert cm < 5 and yaw < 1 and scale_error < 5
    assert first is not None and first <= 4
    assert result.inliers >= 5
    assert session.update(frames).frames == 6
    with pytest.raises(ValueError, match="one sensor"):
        session.update([Keyframe("stranger", 5500, frame.pose, frame.rgb)])


def test_same_layout_wrong_place():
    session = Session(scan_frames(baseline()))
    frames, _ = walk(baseline(919), 1.1)
    for frame in frames:
        result = session.update([frame])
        assert result.state == "not sure" and result.confidence == 0 and result.reason


def test_consensus_and_tracking_reset():
    fixed = np.r_[0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0]
    truth = Transform(-171.0, np.array([1.0, 2.0, 3.0]), 1 / 1.1)
    good = []
    for i in range(6):
        local = fixed.copy()
        local[0] = 0.22 * i
        good.append(Match(local, truth.apply(local), 0.75))
    assert fit([good[0]] * 6).transform is None
    bad = Match(good[1].session, good[5].place, 1.0)
    assert fit([good[0], bad, *good[2:]]).inliers == 5
    assert fit([*good, bad, bad]).transform is None
    assert fit([*good, None, None]).transform is None
    assert fit([*good, bad, bad, good[-1]]).transform is not None


def test_published_browser_previews_keep_session_clock_and_flag_reset():
    from buildup.geometry import Frame
    from buildup.places import unpack

    scene = baseline()
    frames, truth = walk(scene, 1.1)
    stored = []
    for item in frames:
        assert item.k is not None
        # Estimated depth must not be mistaken for measured place geometry.
        f = Frame(item.sensor, item.ms, item.pose, item.k, np.zeros((60, 80), np.uint16), item.rgb)
        row = {
            "pose": item.pose.tolist(),
            "deviceMs": item.ms,
            "provenance": "inferred",
            "evidenceRefs": [item.sensor, "estimated:true"],
        }
        stored.append(unpack(row, f.patch()))
    assert [f.ms for f in stored] == [f.ms for f in frames]
    session = Session(scan_frames(scene))
    initial = session.update(stored[:4])
    assert initial.transform is not None
    cm, deg = errors(initial.transform.apply(stored[3].pose), truth.apply(stored[3].pose))
    assert cm < 5 and deg < 1
    for f in stored[4:]:
        f.pose[0] += 1
    reset = session.update(stored[4:])
    assert reset.transform is None and reset.reason == "Recent views disagree"


def test_moving_35cm_drift_cannot_reuse_a_confident_mount():
    """A good early fit cannot certify the latest monocular track after it drifts."""
    scene = baseline()
    frames, _ = walk(scene, 1.1)
    session = Session(scan_frames(scene))
    assert session.update(frames[:5]).state == "registered"
    frames[-1].pose[1] += 0.35
    last = session.update(frames[5:])
    assert last.state == "not sure" and last.confidence == 0 and last.reason

    # Gradual non-rigid drift across the walk, perpendicular to its baseline.
    frames, _ = walk(scene, 0.9)
    session = Session(scan_frames(scene))
    for frame, drift in zip(frames, np.linspace(0, 0.35, len(frames)), strict=True):
        frame.pose[1] += drift
        answer = session.update([frame])
        assert answer.state == "not sure" and answer.confidence == 0
