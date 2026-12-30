import json
import subprocess
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from supervisor import __main__ as service


def test_lifecycle_and_capacity(tmp_path):
    ids = ["a", "b", "c"]
    api = MagicMock(return_value=ids)

    def spawn(*args):
        return MagicMock(pid=12, poll=MagicMock(return_value=None))

    start = MagicMock(side_effect=spawn)
    sup = service.Supervisor("https://api/api/v1", tmp_path, poll=api, start=start)
    sup.tick(0)
    assert list(sup.groups) == ["a", "b"]
    assert {c.args[0] for c in start.call_args_list} == set(service.WORKERS)
    child = sup.groups["a"].children["change"].process
    api.return_value = ids[1:]
    sup.tick(1)
    api.side_effect = TimeoutError()
    sup.tick(35)
    child.terminate.assert_not_called()
    api.side_effect = None
    api.return_value = ids
    sup.tick(36)
    api.return_value = ids[1:]
    sup.tick(38)
    sup.tick(67)
    child.terminate.assert_not_called()
    child.wait.side_effect = [subprocess.TimeoutExpired("change", 4), 0]
    sup.tick(68)
    child.kill.assert_called_once()
    assert child.wait.call_args_list[0].kwargs["timeout"] > 10
    assert list(sup.groups) == ["b", "c"]


def test_no_rules_based_agent_worker():
    # The Agent model layer takes only agent-model commits.
    assert "agent" not in service.WORKERS


def test_independent_capped_restart(tmp_path):
    start = MagicMock(side_effect=lambda *args: MagicMock(pid=1, poll=MagicMock(return_value=None)))
    sup = service.Supervisor("api", tmp_path, poll=lambda _: ["a"], start=start)
    sup.tick(0)
    children = sup.groups["a"].children
    now = 0
    for delay in (1, 2, 4, 8, 16, 32, 60, 60):
        now += 1
        children["refine"].process.poll.return_value = 1
        sup.tick(now)
        sup.tick(now + delay - 0.1)
        assert children["refine"].process is None
        now += delay
        sup.tick(now)
        assert children["refine"].process
    assert start.call_count == len(service.WORKERS) + 8
    children["refine"].process.poll.return_value = 0
    sup.tick(now + 130)
    assert children["refine"].retry == now + 131


def test_discovery_and_worker_credentials(monkeypatch, tmp_path):
    token = str(uuid4())
    monkeypatch.setenv("API_WRITE_TOKEN", token)
    sid = str(uuid4())
    call = MagicMock()
    call.return_value.__enter__.return_value.read.return_value = json.dumps([sid])
    monkeypatch.setattr(service, "urlopen", call)
    base = "https://api/api/v1"
    assert service.discover(base) == [sid]
    req = call.call_args.args[0]
    assert req.full_url == base + "/scenes/active"
    assert req.get_header("Authorization") == "Bearer " + token
    launch = MagicMock()
    monkeypatch.setattr(subprocess, "Popen", launch)
    url = base + "/scenes/" + sid
    service.spawn("refine", url, tmp_path)
    env = launch.call_args.kwargs["env"]
    assert env["SCENE_URL"] == url and env["API_WRITE_TOKEN"] == token
    assert launch.call_args.args[0][-2:] == [url, str(tmp_path / f"refine-{sid}.sqlite")]


def test_dead_worker_logs_only_frames_and_exception_class(tmp_path, capsys):
    sid = str(uuid4())
    url = "https://api/api/v1/scenes/" + sid
    path = service.stderr_path(tmp_path, "buildup", url)
    secrets = ["xY89", "demo.write-1234", "AbCdEfGhIjKlMnOpQrStUv"]
    path.write_text(
        "Received STUN request with bad remote username xY89\n"
        "Traceback (most recent call last):\n"
        '  File "/app/tools/live/buildup/__main__.py", line 9, in run\n'
        "    await join(room, grant)\n"
        "Cand[:] ufrag xY89 pwd AbCdEfGhIjKlMnOpQrStUv\n"
        "livekit.rtc.ConnectError: Authorization: Bearer demo.write-1234\n"
        "XTimeoutAbCdEfGhIjKlMnOpQrStUv\n"
        "xY89Error\n"
    )
    tail = service.failure_tail(path)
    assert tail == ["__main__.py:9 in run", "livekit.rtc.ConnectError"]
    assert not any(s in "\n".join(tail) for s in secrets)
    path.write_text("Received STUN request with bad remote username xY89\n")
    assert service.failure_tail(path) == []
    child = MagicMock(pid=1, poll=MagicMock(return_value=1))
    sup = service.Supervisor(
        "https://api/api/v1",
        tmp_path,
        poll=MagicMock(return_value=[sid]),
        start=MagicMock(return_value=child),
    )
    sup.tick(0)
    capsys.readouterr()
    path.write_text("Traceback (most recent call last):\nValueError: bad pose\n")
    sup.tick(1)
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    exits = [e for e in events if e["event"] == "worker_exit" and e["worker"] == "buildup"]
    assert exits and exits[0]["error"] == ["ValueError"]


def test_stderr_is_bounded_and_removed_with_the_scene(tmp_path, monkeypatch):
    sid = str(uuid4())
    url = "https://api/api/v1/scenes/" + sid
    path = service.stderr_path(tmp_path, "change", url)
    monkeypatch.setattr(service, "STDERR_LIMIT", 10)
    path.write_bytes(b"x" * 11)
    service.trim(path)
    assert path.stat().st_size == 0
    running = MagicMock(pid=1, poll=MagicMock(return_value=None))
    api = MagicMock(return_value=[sid])
    sup = service.Supervisor(
        "https://api/api/v1", tmp_path, poll=api, start=MagicMock(return_value=running), grace=0
    )
    sup.tick(0)
    path.write_bytes(b"x")
    api.return_value = []
    sup.tick(1)
    sup.tick(2)
    assert not path.exists()


def test_worker_stdout_relays_only_structured_events(tmp_path, capsys, monkeypatch):
    """Native libraries can print ICE credentials to stdout too. Only JSON event
    lines reach the supervisor's stdout (Fly logs); the rest stays in the
    bounded, owner-only local file."""
    import io
    import os
    import stat

    sid = str(uuid4())
    url = "https://api/api/v1/scenes/" + sid
    path = service.stderr_path(tmp_path, "buildup", url)
    secret = "AbCdEfGhIjKlMnOpQrStUv"
    lines = [
        b'{"event": "room_joined", "worker": "buildup", "path": "direct"}\n',
        f'{{"event":"candidate","credential":"{secret}"}}\n'.encode(),
        f'{{"event":"room_joined","token":"{secret}"}}\n'.encode(),
        f"a=ice-pwd:{secret}\n".encode(),
        f'{{"candidate": "ufrag {secret}"}}\n'.encode(),
        b'["room_joined"]\n',
        b"\xff\xfe not text\n",
    ]
    service.relay(io.BytesIO(b"".join(lines)), path)
    out = capsys.readouterr().out
    assert [json.loads(line)["event"] for line in out.splitlines()] == ["room_joined"]
    assert secret not in out
    kept = path.read_bytes()
    assert kept == b"".join(lines[1:])
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    # spawn pipes stdout through the relay and never lets the child inherit it.
    launch = MagicMock()
    launch.return_value.stdout = io.BytesIO(b"ufrag xY89\n")
    monkeypatch.setattr(subprocess, "Popen", launch)
    service.spawn("change", url, tmp_path)
    assert launch.call_args.kwargs["stdout"] is subprocess.PIPE
    assert launch.call_args.kwargs["stderr"] is not None


def idle_supervisor(tmp_path, poll, idle_exit=600.0):
    start = MagicMock(side_effect=lambda *a: MagicMock(pid=1, poll=MagicMock(return_value=None)))
    return service.Supervisor(
        "api", tmp_path, poll=poll, start=start, idle_exit=idle_exit, grace=30, now=0
    )


def test_idle_exit_waits_for_no_scene_no_group_and_no_recent_wake(tmp_path):
    seen = service.Active()
    sup = idle_supervisor(tmp_path, MagicMock(return_value=seen))
    sup.tick(0)
    # Booting counts as wanted: an empty room for 599 s keeps the machine up.
    assert not sup.idle(599)
    assert sup.idle(600)
    # A scene keeps it up for as long as it is active, then the group's grace, then 600 s.
    sup = idle_supervisor(tmp_path, MagicMock(return_value=["a"]))
    sup.tick(1000)
    assert not sup.idle(5000)
    sup.poll.return_value = service.Active()
    sup.tick(5000)
    sup.tick(5031)
    assert not sup.groups
    assert not sup.idle(5030 + 599)
    assert sup.idle(5031 + 600)


def test_a_recent_wake_reported_by_the_api_holds_the_machine(tmp_path):
    seen = service.Active()
    sup = idle_supervisor(tmp_path, MagicMock(return_value=seen))
    seen.wanted_age = 10
    sup.tick(900)
    # The app foregrounded 10 s before this poll: wanted until 890 + 600.
    assert not sup.idle(1489)
    assert sup.idle(1490)


def test_an_api_outage_does_not_hold_an_idle_machine_forever(tmp_path):
    sup = idle_supervisor(tmp_path, MagicMock(side_effect=OSError()))
    sup.tick(0)
    sup.tick(700)
    assert sup.idle(700)


def test_zero_idle_exit_never_stops_and_negative_is_rejected(tmp_path):
    sup = idle_supervisor(tmp_path, MagicMock(return_value=[]), idle_exit=0)
    sup.tick(0)
    assert not sup.idle(10**9)
    try:
        idle_supervisor(tmp_path, MagicMock(return_value=[]), idle_exit=-1)
    except ValueError:
        pass
    else:
        raise AssertionError("negative idle exit accepted")


def test_discovery_reads_the_wanted_age_header(monkeypatch):
    monkeypatch.setenv("API_WRITE_TOKEN", "t" * 20)
    call = MagicMock()
    response = call.return_value.__enter__.return_value
    response.read.return_value = "[]"
    response.headers = {"X-Live-Wanted-Age": "42"}
    monkeypatch.setattr(service, "urlopen", call)
    assert service.discover("https://api").wanted_age == 42
    for bad in ("", "nan", "-1", "x", None):
        response.headers = {"X-Live-Wanted-Age": bad} if bad is not None else {}
        assert service.discover("https://api").wanted_age is None


def test_a_builder_says_who_it_is_and_refuses_an_api_that_does_not_assign(monkeypatch):
    monkeypatch.setenv("API_WRITE_TOKEN", "t" * 20)
    sid = str(uuid4())
    call = MagicMock()
    response = call.return_value.__enter__.return_value
    response.read.return_value = json.dumps([sid])
    response.headers = {"X-Live-Builder": "m1"}
    monkeypatch.setattr(service, "urlopen", call)
    assert service.discover("https://api", "m1", 2, [sid, "x"]) == [sid]
    sent = dict(call.call_args.args[0].header_items())
    assert sent["X-live-builder"] == "m1" and sent["X-live-builder-slots"] == "2"
    assert sent["X-live-builder-scenes"] == sid + ",x"
    # An older API answers every scene to every machine.
    response.headers = {}
    with pytest.raises(service.NotAssigned):
        service.discover("https://api", "m1")
    # Outside Fly there is one supervisor and it takes them all.
    assert service.discover("https://api") == [sid]


def test_api_latency_is_logged_without_identifiers(tmp_path, capsys):
    sup = idle_supervisor(tmp_path, MagicMock(return_value=[]))
    for i in range(60):
        sup.tick(i)
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    latency = [line for line in lines if line["event"] == "api_latency"]
    assert len(latency) == 1 and set(latency[0]) == {"event", "p50_ms", "max_ms", "samples"}


async def test_idle_teardown_does_not_interrupt_an_inflight_scene_job(tmp_path, monkeypatch):
    from supervisor.jobs import scene_job

    monkeypatch.setenv("LIVE_STATE", str(tmp_path))
    monkeypatch.setenv("SCENE_URL", "https://api/scenes/a")

    active = service.Active(["a"])
    sup = idle_supervisor(tmp_path, MagicMock(return_value=active))
    sup.tick(0)
    child = sup.groups["a"].children["refine"].process
    active.clear()
    sup.tick(1)

    @scene_job
    async def finish_write():
        sup.tick(700)
        child.terminate.assert_not_called()
        assert not sup.idle(700)

    await finish_write()
    sup.tick(701)
    child.terminate.assert_called_once()
    assert not sup.groups
    assert not sup.idle(1300)
    assert sup.idle(1301)


def test_draw_priority_and_filtered_steps(monkeypatch, tmp_path, capsys):
    import io

    priority = MagicMock()
    monkeypatch.setattr(service.os, "setpriority", priority, raising=False)
    monkeypatch.setattr(
        service.subprocess, "Popen", lambda *a, **kw: MagicMock(pid=82, stdout=None)
    )
    for name in (*service.WORKERS, "draw"):
        service.spawn(name, "local/test", tmp_path)
    assert priority.call_count == len(service.WORKERS)
    priority.assert_called_with(service.os.PRIO_PROCESS, 82, 10)
    monkeypatch.delattr(service.os, "setpriority")
    service.spawn("vision", "local/test", tmp_path)
    event = {
        "event": "draw_step",
        "worker": "draw",
        "scene": "test",
        "step": "capture",
        "ms": 50,
        "ok": 1,
    }
    lines = [event, event | {"message": "private"}]
    service.relay(
        io.BytesIO("".join(json.dumps(e) + "\n" for e in lines).encode()), tmp_path / "stderr"
    )
    assert json.loads(capsys.readouterr().out) == event
