import json
import subprocess
from unittest.mock import MagicMock
from uuid import uuid4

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
    assert "agent" not in service.WORKERS  # Launched only by the subscription service.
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


def test_independent_capped_restart(tmp_path):
    start = MagicMock(side_effect=lambda *args: MagicMock(pid=1, poll=MagicMock(return_value=None)))
    sup = service.Supervisor("api", tmp_path, poll=lambda _: ["a"], start=start)
    sup.tick(0)
    children = sup.groups["a"].children
    now = 0
    for delay in (1, 2, 4, 8, 16, 32, 60, 60):
        now += 1
        children["change"].process.poll.return_value = 1
        sup.tick(now)
        sup.tick(now + delay - 0.1)
        assert children["change"].process is None
        now += delay
        sup.tick(now)
        assert children["change"].process
    assert start.call_count == len(service.WORKERS) + 8
    children["change"].process.poll.return_value = 0
    sup.tick(now + 130)
    assert children["change"].retry == now + 131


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
        b'{"event":"agent_checked","checked":2,"committed":1}\n',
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
