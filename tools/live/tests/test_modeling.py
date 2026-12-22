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


def wall():
    p = Part(np.array([1.5, 0, -2.5]), np.array([4, 4, 1]), np.eye(3), 0x555555)
    return dict(key="wall", name="wall", stage="shell", parts=[p.data()])


def test_fit_and_perception():
    from agent.analysis_tools import perceive, solve, check_motion, validate

    f = view(85)
    assert validate([wall()])[0]["bounds"] == [-0.5, -2, -3, 3.5, 2, -2]
    with pytest.raises(ValueError):
        validate([wall(), wall()])
    assert perceive("normals", f)["normals"][10][10] == [0, 0, 1]  # Faces the sensor.
    assert perceive("match", f, f) == dict(matches=[])
    assert solve("material", f, {"pixels": [[1, 2], [2, 2]]})["color"] == 0x555555
    assert check_motion([dict(frame=f.ref, xyz=[1.5, 0, -2])], {f.ref: f})["meanMm"] == 0


async def test_scope_and_mcp(tmp_path):
    import json
    from unittest.mock import AsyncMock
    from agent.workspace import Workspace, download
    from agent.tools import Studio, studio_tools, endpoint, review_tools
    from agent.vision import jpeg
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    work = Workspace(tmp_path)
    command = work.command("pwd")
    assert "--unshare-all" in command and "--clearenv" in command and "--share-net" not in command
    assert "/home" not in command and "--new-session" in command
    work.write("scene.json", json.dumps([wall()]).encode())
    work.write("notes.md", b"test")
    (tmp_path / "bad.py").symlink_to(tmp_path / "notes.md")
    with pytest.raises(ValueError):
        work.snapshot()
    (tmp_path / "bad.py").unlink()
    with pytest.raises(ValueError):
        work.write("../outside", b"x")
    for bad in ("https://127.0.0.1/", "http://example.com", "https://[::1]/"):
        with pytest.raises(ValueError):
            await download(bad)
    f = view(85)
    job = Studio(work, "here", {f.ref: f}, [], [], [], {}, AsyncMock(), AsyncMock())
    async with (
        endpoint(studio_tools(job)) as url,
        streamable_http_client(url) as (reader, writer, _),
        ClientSession(reader, writer) as client,
    ):
        await client.initialize()
        tools = {t.name for t in (await client.list_tools()).tools}
        assert {"shell", "act", "fit", "check", "see", "perception", "build", "dynamics"} <= tools
        frames = await client.call_tool("see", {})
        assert frames.structuredContent["frames"][0]["ref"] == f.ref
        assert (await client.call_tool("image", dict(ref="held"))).isError
        assert not (await client.call_tool("check", dict(ref=f.ref))).isError
        assert not (await client.call_tool("act", dict(action="propose"))).isError
        assert job.proposed and job.source
        assert (await client.call_tool("act", dict(action="propose"))).isError
    reviewer, seen = review_tools([jpeg(f.image)])
    assert [t.name for t in await reviewer.list_tools()] == ["compare"]
    await reviewer.call_tool("compare", {"index": 0})
    assert seen == {0}
