from dataclasses import replace
from datetime import datetime, timezone

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from agent.evidence import Window, ready
from agent.geometry import Frame, Part
from agent.judge import improves, score
from agent.rendering import boxes, photo, render, overlays
from change.rebuild import move_instance


def view(i=0, angle=0):
    pose = (1.5, 0, 0, *Rotation.from_euler("y", angle, degrees=True).as_quat())
    return Frame(
        f"kf:cam:{i}",
        pose,
        (64, 64, 32, 32),
        np.full((64, 64, 3), i, np.uint8),
        np.full((32, 32), 2000, np.uint16),
    )


def test_trigger_and_isolation():
    frames = [view(i, i % 3 * 20 - 20) for i in range(40)]
    split = Window.split(frames)
    held = {f.ref for f in split.held}
    assert held and held.isdisjoint(f.ref for f in split.training)
    assert held == {f.ref for f in Window.split(frames[::-1]).held}
    assert not ready([view(i) for i in range(4)])
    assert not Window.split([replace(view(), depth=None)]).training
    snap = {"scene": {}, "events": []}
    job = split.next_job(snap, {})
    assert job
    state = {"completed": {job["region"]: job["fingerprint"]}}
    assert not split.next_job(snap, state)
    assert split.next_job(dict(snap, events=[dict(id="move", kind="changed")]), state)
    state["tasks"] = [dict(id="one", due=datetime.now(timezone.utc).isoformat())]
    assert split.next_job(snap, state)["task"] == "one"
    snap["scene"]["stoppedAt"] = "now"
    assert not split.next_job(snap, state)
    snap["scene"]["keepImproving"] = True
    assert split.next_job(snap, state)


def test_z_buffer_and_paired_scoring():
    f = view(85)
    wall = Part(np.array([1.5, 0, -2.5]), np.array([4, 4, 1]), np.eye(3), 0x555555)
    far = replace(wall, center=np.array([1.5, 0, -3.5]), color=0)
    mesh = [boxes([wall, far])]
    image, z = render(mesh, f)
    assert np.array_equal(image, f.image)
    np.testing.assert_allclose(z, 2000, rtol=np.finfo(np.float32).eps * 8)
    assert not overlays(f, image, z)[1].any()
    same = score(mesh, [f], lambda a, b: np.abs(a - b).mean())["metrics"]
    assert same["psnr"] == 120 and same["lpips"] == 0
    assert improves(dict(same, psnr=90), same)
    for bad in (
        same,
        dict(same, lpips=1, psnr=121),
        dict(same, depthMm=1, psnr=121),
        dict(same, lpips=float("nan")),
        dict(same, psnr=float("inf")),
    ):
        assert not improves(same, bad)
    for held in ([], [f]):
        with pytest.raises(ValueError):
            score(mesh, held, lambda *_: float("nan"))
    with_hole = f.depth.copy()
    with_hole[12:20, 12:20] = 0
    projected, d = render([photo(replace(f, depth=with_hole))], f)
    assert projected[8, 8, 0] == 85 and not d[32, 32]
    assert score([], [f], lambda *_: 0)["metrics"]["depthMm"] == 10000


def test_legacy_mover_cannot_rewrite_reviewed_parts():
    assert move_instance([{"layer": "agent/big", "id": "agent:model:lamp"}], None, None, []) is None
