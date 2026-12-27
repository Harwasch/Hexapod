from dataclasses import replace
from datetime import UTC, datetime

import numpy as np
import pytest
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from agent.evidence import Window, ready
from agent.geometry import Frame, Part
from agent.judge import score
from agent.model_ratchet import assess
from agent.rendering import boxes, overlays, photo, render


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
    assert split.next_job(dict(snap, events=[{"id": "move", "kind": "changed"}]), state)
    state["tasks"] = [{"id": "one", "due": datetime.now(UTC).isoformat()}]
    assert split.next_job(snap, state)["task"] == "one"
    snap["scene"]["stoppedAt"] = "now"
    assert not split.next_job(snap, state)
    snap["scene"]["keepImproving"] = True
    assert split.next_job(snap, state)


def test_service_uses_scoped_credentials_and_headless_software_rendering():
    from pathlib import Path

    unit = Path(__file__).resolve().parents[1] / "agent" / "scene-modeling.service"
    assert "UnsetEnvironment=API_WRITE_TOKEN" in unit.read_text()
    assert "Environment=LIBGL_ALWAYS_SOFTWARE=1 EGL_PLATFORM=surfaceless" in unit.read_text()


def test_egl_init_failure_retries_with_software(monkeypatch):
    import os

    from agent import rendering

    create = rendering.gl.create_context
    attempts = []
    monkeypatch.delenv("LIBGL_ALWAYS_SOFTWARE", raising=False)
    monkeypatch.setenv("EGL_PLATFORM", "x11")

    def unavailable_device(**kwargs):
        attempts.append((os.getenv("LIBGL_ALWAYS_SOFTWARE"), os.getenv("EGL_PLATFORM")))
        if len(attempts) == 1:
            raise Exception("eglInitialize failed (0x3001)")  # noqa: TRY002 - glcontext's error
        return create(**kwargs)

    monkeypatch.setattr(rendering.gl, "create_context", unavailable_device)
    image, depth = render([photo(view(85))], view(85))
    assert attempts == [(None, "x11"), ("1", "surfaceless")]
    assert image[32, 32, 0] == 85 and depth[32, 32] == pytest.approx(2000)
    assert "LIBGL_ALWAYS_SOFTWARE" not in os.environ
    assert os.environ["EGL_PLATFORM"] == "x11"


@pytest.mark.parametrize("error", ["eglInitialize failed (0x3001)", "unsupported version"])
def test_egl_failure_does_not_loop_or_hide_unrelated_errors(monkeypatch, error):
    from unittest.mock import Mock

    from agent import rendering

    monkeypatch.setenv("LIBGL_ALWAYS_SOFTWARE", "1" if error.startswith("egl") else "0")
    monkeypatch.setenv("EGL_PLATFORM", "surfaceless")
    create = Mock(side_effect=RuntimeError(error))
    monkeypatch.setattr(rendering.gl, "create_context", create)
    with pytest.raises(RuntimeError) as exc:
        render([], view())
    assert str(exc.value) == error
    create.assert_called_once()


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

    def compare(old, new):
        return assess([{"ref": f.ref, "before": old, "repeat": old, "score": new}], [f.ref])

    assert compare(dict(same, psnr=90), same).improved
    for bad in (
        same,
        dict(same, lpips=1, psnr=121),
        dict(same, depthMm=1, psnr=121),
    ):
        assert not compare(same, bad).improved
    for invalid in (dict(same, lpips=float("nan")), dict(same, psnr=float("inf"))):
        with pytest.raises(ValueError):
            compare(same, invalid)
    for held in ([], [f]):
        with pytest.raises(ValueError):
            score(mesh, held, lambda *_: float("nan"))
    with_hole = f.depth.copy()
    with_hole[12:20, 12:20] = 0
    projected, d = render([photo(replace(f, depth=with_hole))], f)
    assert projected[8, 8, 0] == 85 and not d[32, 32]
    assert score([], [f], lambda *_: 0)["metrics"]["depthMm"] == 10000


def wall():
    p = Part(np.array([1.5, 0, -2.5]), np.array([4, 4, 1]), np.eye(3), 0x555555)
    return {"key": "wall", "name": "wall", "stage": "shell", "parts": [p.data()]}


def test_fit_and_perception():
    from agent.analysis_tools import check_motion, perceive, solve, validate

    f = view(85)
    assert validate([wall()])[0]["bounds"] == [-0.5, -2, -3, 3.5, 2, -2]
    with pytest.raises(ValueError):
        validate([wall(), wall()])
    assert perceive("normals", f)["normals"][10][10] == [0, 0, 1]  # Faces the sensor.
    assert perceive("match", f, f) == {"matches": []}
    assert solve("material", f, {"pixels": [[1, 2], [2, 2]]})["color"] == 0x555555
    assert check_motion([{"frame": f.ref, "xyz": [1.5, 0, -2]}], {f.ref: f})["meanMm"] == 0


async def test_scope_and_mcp(tmp_path):
    import json
    from unittest.mock import AsyncMock

    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    from agent.tools import Studio, endpoint, review_tools, studio_tools
    from agent.vision import jpeg
    from agent.workspace import Workspace, download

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
        assert (await client.call_tool("image", {"ref": "held"})).isError
        assert not (await client.call_tool("check", {"ref": f.ref})).isError
        assert not (await client.call_tool("act", {"action": "propose"})).isError
        assert job.proposed and job.source
        assert (await client.call_tool("act", {"action": "propose"})).isError
    reviewer, seen = review_tools([jpeg(f.image)])
    assert [t.name for t in await reviewer.list_tools()] == ["compare"]
    await reviewer.call_tool("compare", {"index": 0})
    assert seen == {0}


async def test_model_boundary_and_quotas(monkeypatch, tmp_path):
    from unittest.mock import AsyncMock

    from agent.compute import Compute
    from agent.models import codex, environment
    from agent.tools import Studio
    from agent.workspace import Blocked

    monkeypatch.delenv("AGENT_AUTH", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "unused")
    monkeypatch.setenv("API_WRITE_TOKEN", "unused")
    monkeypatch.setenv("AGENT_WRITE_TOKEN", "unused")
    assert "ANTHROPIC_API_KEY" not in environment("opus")
    for author in ("opus", "astra"):
        assert {"API_WRITE_TOKEN", "AGENT_WRITE_TOKEN"}.isdisjoint(environment(author))
    assert "gpt-6.3-astra" in codex("http://localhost")
    assert "shell_tool" in codex("http://localhost")
    monkeypatch.setenv("AGENT_AUTH", "keys")
    assert environment("opus")["ANTHROPIC_API_KEY"] == "unused"
    s = Studio(None, "", {}, [], [], [], {}, AsyncMock(), AsyncMock(), remaining=1)
    s.step("one")
    with pytest.raises(Blocked):
        s.step("two")
    reserve = AsyncMock()
    compute = Compute(reserve)
    monkeypatch.delenv("AGENT_MODAL_APP", raising=False)
    with pytest.raises(Blocked):
        await compute("judge", {})
    monkeypatch.setenv("AGENT_MODAL_APP", "test")
    monkeypatch.setenv("AGENT_MODAL_CALL_CENTS", "50")
    compute.cents = 451
    with pytest.raises(Blocked):
        await compute("judge", {})
    reserve.assert_not_called()


@pytest.mark.parametrize("reject", ["", "numeric", "review", "unseen", "last_call"])
async def test_two_contexts_per_edit_and_only_reviewed_writes(monkeypatch, tmp_path, reject):
    import base64
    import json
    from unittest.mock import AsyncMock, MagicMock

    from agent.rendering import encode_photo
    from agent.runner import Job
    from agent.vision import jpeg
    from agent.workspace import Workspace

    monkeypatch.setenv("AGENT_MODAL_APP", "test")
    monkeypatch.setenv("AGENT_MODAL_CALL_CENTS", "500" if reject == "last_call" else "50")
    order = []
    drafts = []
    room = MagicMock(mesh={})

    async def api(path, body=None):
        if path == "/library":
            return {"classes": [], "instances": []}
        if path == "/agent/versions":
            order.append("persist")
            drafts.append(body)
            at = "2026-12-21T00:00:00Z"
            return {
                "revisions": [
                    {
                        "op": "upsert",
                        "elementId": "agent:model:wall",
                        "version": len(drafts),
                        "createdAt": at,
                        "effectiveAt": at,
                    }
                ]
            }
        assert path == "/agent/steps"
        return {}

    async def publish(body, topic, reliable):
        assert topic == "state" and reliable
        delta = json.loads(body)
        assert delta["element"]["version"] == len(drafts)
        assert delta["element"]["receivedMs"] == delta["ms"]
        order.append("publish")

    room.api = api
    room.rtc.local_participant.publish_data = publish
    job = Job(
        room,
        {"scene": {"id": "place"}, "elements": [], "events": []},
        {"lease": {"id": "job", "region": "0,0"}, "versions": [], "tasks": []},
        Window([view(4)], [view(85)]),
    )
    monkeypatch.setattr(Workspace, "start", AsyncMock())

    async def ask(role, prompt, tools):
        names = {tool.name for tool in await tools.list_tools()}
        if names == {"compare"}:
            order.append("review " + role)
            if reject != "unseen":
                await tools.call_tool("compare", {"index": 0})
            return "APPROVE" if reject != "review" else "REJECT"
        order.append("build " + role)
        item = wall()
        item["parts"][0]["color"] = 4 + len(drafts)
        (tmp_path / "scene.json").write_text(json.dumps([item]))
        await tools.call_tool("act", {"action": "propose"})
        return "OK"

    job.models.ask = ask

    async def compute(self, op, payload):
        self.cents += 500 if reject == "last_call" else 50
        order.append("judge")
        assert op == "judge" and payload["held"][0].ref == "kf:cam:85"
        if not drafts:
            # The runner freezes its own training import even when the builder
            # proposes a box with no scan assets. A touch must use v1 instead.
            (baseline,) = payload["old"]
            assert baseline["meshFormat"] == "photo-v1"
            assert base64.b64decode(baseline["meshBase64"]) == encode_photo(view(4))
        else:
            assert payload["old"] == drafts[-1]["objects"]
        before = {"psnr": 20 + len(drafts), "lpips": 0.1, "depthMm": 10}
        after = dict(before, psnr=before["psnr"] + 1, depthMm=11 if reject == "numeric" else 10)
        return {
            "before": before,
            "score": after,
            "samples": [{"ref": "kf:cam:85", "before": before, "repeat": before, "score": after}],
            "worst": [jpeg(view(85).image)],
        }

    monkeypatch.setattr(type(job.compute), "__call__", compute)
    await job.run(tmp_path)
    if reject == "last_call":
        assert len(drafts) == 1
        assert "build astra" not in order
    elif reject:
        assert not drafts
        assert ("review astra" in order) == (reject != "numeric")
    else:
        assert order == [
            "build opus",
            "judge",
            "review astra",
            "persist",
            "publish",
            "build astra",
            "judge",
            "review opus",
            "persist",
            "publish",
        ]
        assert [d["parent"] for d in drafts] == [0, 1]
        assert all(d["held"] == ["kf:cam:85"] and d["evidence"] == ["kf:cam:4"] for d in drafts)


async def test_failure_releases_job_and_records_block(monkeypatch):
    from unittest.mock import AsyncMock, MagicMock

    from agent.runner import Job
    from agent.workspace import Blocked

    room = MagicMock(api=AsyncMock())
    job = Job(room, {}, {"lease": {"id": "job"}}, Window([], []))
    job.run = AsyncMock(side_effect=Blocked("quota"))
    await job.execute()
    room.api.assert_awaited_once_with(
        "/agent/steps", {"lease": "job", "action": "blocked", "reason": "quota"}
    )


def test_flat_color_assets_share_the_judge_camera():
    import struct

    from agent.analysis_tools import validate
    from agent.rendering import geometry

    triangle = b"".join(
        struct.pack("<fff4B", x, y, -2, 5, 125, 250, 255) for x, y in [(0, -1), (3, -1), (1.5, 1)]
    )
    obj = {"key": "shape", "name": "panel", "mesh": "panel.tri", "stage": "shell"}
    with pytest.raises(ValueError):
        validate([obj], lambda _: triangle[:-1])
    objects = validate([obj], lambda _: triangle)
    color, depth = render(geometry(objects), view())
    assert color[32, 32].tolist() == [5, 125, 250]
    assert depth[32, 32] == pytest.approx(2000)
    assert validate(objects) == objects


async def test_read_only_replay(tmp_path, monkeypatch):
    import json

    from agent import replay
    from buildup.geometry import Frame as Patch

    folder = tmp_path / "previews"
    folder.mkdir()
    snapshots = []
    for i in range(24):
        f = view(i * 10)
        patch = Patch("cam", i, np.asarray(f.pose), np.array([1, 1, 0.5, 0.5]), f.depth, f.image)
        (folder / str(i)).write_bytes(patch.patch())
        snapshots.append(
            {
                "id": f.ref,
                "class": "keyframe",
                "version": i,
                "layer": "photo",
                "evidenceRefs": ["cam"],
                "pose": f.pose,
            }
        )
    (tmp_path / "snapshot").write_text(
        json.dumps(
            {
                "sensors": [{"id": "current", "aliases": ["cam"], "simulated": True}],
                "elements": snapshots,
            }
        )
    )
    monkeypatch.setattr(replay, "perceptual", lambda: lambda x, y: float(abs(x - y).mean()))
    before = sorted(f.name for f in tmp_path.rglob("*"))
    report = await replay.replay(str(tmp_path), [])
    assert sorted(f.name for f in tmp_path.rglob("*")) == before
    assert report["simulated"] and report["held"] and report["modalCents"] == 0
    assert report["classical"]["depthMm"] >= 0


async def test_namespace_probe_never_falls_back_to_host(tmp_path):
    from agent.workspace import Blocked, Workspace

    work = Workspace(tmp_path)
    try:
        await work.start("", [], [])
    except Blocked as e:
        assert str(e) == "sandbox unavailable"
        assert not (tmp_path / ".git").exists()
    else:
        assert (tmp_path / ".git").exists()
        assert (
            await work.execute('test -z "$API_WRITE_TOKEN" && test ! -e /home/harrison')
        ).startswith("exit 0")


def test_unready_revisit_does_not_block_other_ready_work():
    split = Window.split([view(i, i % 3 * 20 - 20) for i in range(40)])
    snapshot = {"scene": {}, "events": []}
    due = datetime.now(UTC).isoformat()
    tasks = [{"id": "revisit", "region": "8,8", "due": due}]
    ready_job = split.next_job(snapshot, {})
    assert ready_job and split.next_job(snapshot, {"tasks": tasks}) == ready_job
    tasks.append({"id": "nudge", "due": due})
    assert split.next_job(snapshot, {"tasks": tasks})["task"] == "nudge"


@pytest.mark.parametrize("outcome", ["approved", "items", "turns", "numeric", "veto"])
async def test_touches_have_separate_limits_but_still_need_both_gates(
    outcome, monkeypatch, tmp_path, capsys
):
    import asyncio
    import json
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock, MagicMock

    from agent import models
    from agent.runner import Job
    from agent.vision import jpeg
    from agent.workspace import Blocked, Workspace

    monkeypatch.delenv("AGENT_EVIDENCE_DIR", raising=False)
    monkeypatch.delenv("AGENT_AUTH", raising=False)
    monkeypatch.setattr(Workspace, "execute", AsyncMock(return_value="exit 0\n"))
    room = MagicMock(api=AsyncMock(return_value={"classes": [], "instances": [], "revisions": []}))
    job = Job(
        room,
        {"scene": {"id": "place"}, "elements": [], "events": []},
        {"lease": {"id": "job", "region": "0,0"}, "versions": [], "tasks": []},
        Window([view(4)], [view(85)]),
    )
    before = {"psnr": 20, "lpips": 0.1, "depthMm": 10}
    better = dict(before, psnr=21)

    def measurement(old, new):
        return {
            "before": old,
            "score": new,
            "samples": [{"ref": "kf:cam:85", "before": old, "repeat": old, "score": new}],
            "worst": [jpeg(view(85).image)],
        }

    job.compute = AsyncMock(
        side_effect=[
            measurement(before, better),
            measurement(better, before if outcome == "numeric" else dict(better, psnr=22)),
        ]
    )
    job.compute.check_judge = MagicMock()
    sessions = []

    @asynccontextmanager
    async def endpoint(mcp):
        if len(sessions) in (0, 2):
            # Opus spends all 24 studio calls. Astra must still be able to propose.
            if not sessions:
                for _ in range(23):
                    await mcp.call_tool("see", {"kind": "library"})
            obj = wall()
            obj["parts"][0]["color"] += len(sessions)
            (tmp_path / "scene.json").write_text(json.dumps([obj]))
            await mcp.call_tool("act", {"action": "propose"})
        else:
            await mcp.call_tool("compare", {"index": 0})
        yield "http://localhost"

    async def launch(*args, **kwargs):
        proc = MagicMock(returncode=0, wait=AsyncMock(return_value=0))
        proc.stdin.drain = AsyncMock()
        proc.stdout = asyncio.StreamReader()
        index = len(sessions)
        sessions.append(proc)
        if index in (0, 3):
            assert args[1].endswith("opus.py")
            turns = 22 if not index else 8 + (outcome == "turns")
            verdict = "REJECT" if outcome == "veto" else "APPROVE"
            events = [{"type": "result", "turns": turns, "cost": 1, "answer": verdict}]
        else:
            assert args[0] == "codex"
            count = 10 if index == 1 else 24 + (outcome == "items")
            events = [{"type": "item.completed", "item": {"type": "reasoning"}}] * (count - 1)
            events.append(
                {"type": "item.completed", "item": {"type": "agent_message", "text": "APPROVE"}}
            )
        for event in events:
            proc.stdout.feed_data(json.dumps(event).encode() + b"\n")
        proc.stdout.feed_eof()
        return proc

    monkeypatch.setattr(models, "endpoint", endpoint)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", launch)
    if outcome in {"items", "turns"}:
        with pytest.raises(Blocked, match="model budget"):
            await job.build(Workspace(tmp_path))
    else:
        await job.build(Workspace(tmp_path))
    payload = json.loads(sessions[0].stdin.write.call_args.args[0])
    assert payload["model"] == "claude-opus-5-6"

    drafts = [c.args[1] for c in room.api.await_args_list if c.args[0] == "/agent/versions"]
    assert [d["author"] for d in drafts] == (
        ["opus", "astra"] if outcome == "approved" else ["opus"]
    )
    assert len(sessions) == (3 if outcome in {"items", "numeric"} else 4)
    if len(sessions) == 4:
        request = json.loads(sessions[3].stdin.write.call_args.args[0])
        assert request["turns"] == 8 and request["budget"] == 2
    logs = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    (budget,) = [event for event in logs if event["event"] == "touches budget"]
    assert budget["items"] == 24 + (outcome == "items")
    assert budget["turns"] == (8 + (outcome == "turns") if len(sessions) == 4 else 0)
    assert budget["calls"] == 1
