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
