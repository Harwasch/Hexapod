import json
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from protocol import Packet
from scripts import prod_smoke as smoke


async def test_correlates_only_own_packets(monkeypatch):
    phone = smoke.Phone("local")
    phone.sid = "mine"
    packet = Packet("pose", 2, (0, 0, 0, 0, 0, 0, 1))
    phone.sent["pose", 2] = 5
    data = MagicMock(topic="pose", data=packet.encode())
    data.participant.identity = "sensor:other"
    phone.receive(data)
    assert not phone.samples["pose"]
    data.participant.identity = "sensor:mine"
    with monkeypatch.context() as m:
        m.setattr(smoke.time, "monotonic", lambda: 5.01)
        phone.receive(data)
        phone.receive(data)
    with pytest.raises(RuntimeError):
        phone.latency()
    phone.samples["mesh"] = [2, 6]
    assert phone.latency() == {
        "pose": {"count": 1, "p50": 10, "p95": 10},
        "mesh": {"count": 2, "p50": 4, "p95": 5.8},
    }


@pytest.mark.parametrize("fail", [True, False])
async def test_join_cleans_even_on_failure(monkeypatch, fail):
    http = MagicMock()
    factory = MagicMock()
    factory.return_value.__aenter__.return_value = http
    monkeypatch.setattr(smoke.aiohttp, "ClientSession", factory)
    sid = str(uuid4())
    response = http.post.return_value.__aenter__.return_value
    response.raise_for_status = MagicMock()
    http.delete.return_value.__aenter__.return_value.raise_for_status = MagicMock()
    response.json = AsyncMock(side_effect=[{"id": sid}, {"url": "local", "token": str(uuid4())}])
    http.get.return_value.__aenter__.return_value.status = 404
    room = MagicMock(
        connect=AsyncMock(side_effect=ValueError() if fail else None), disconnect=AsyncMock()
    )
    monkeypatch.setattr(smoke.rtc, "Room", lambda: room)
    report = {}
    try:
        await smoke.run("https://api", 10, True, report)
    except ValueError:
        assert fail
    assert report.get("joined", False) is not fail
    assert report["deleted"]
    http.delete.assert_called_once_with("https://api/api/v1/scenes/" + sid)
    room.disconnect.assert_awaited_once()


async def test_milestones_require_splat_and_shell(monkeypatch):
    http = MagicMock()

    def reply(rows):
        ctx = MagicMock()
        r = ctx.__aenter__.return_value
        r.raise_for_status = MagicMock()
        r.json = AsyncMock(return_value=rows)
        r.read = AsyncMock(return_value=b"preview")
        return ctx

    http.get.side_effect = [
        reply([{"layer": "photo", "class": "keyframe"}]),
        reply([{"layer": "agent/shell"}, {"layer": "photo", "class": "spz", "version": 5}]),
        reply(None),
    ]
    monkeypatch.setattr(smoke.asyncio, "sleep", AsyncMock())
    report = {}
    await smoke.wait_for_geometry(http, "local", smoke.time.monotonic(), report)
    assert set(report) == {"firstSplatSeconds", "firstShellSeconds"}
    assert http.get.call_args.args == ("local/previews/5",)


def test_api_origin():
    assert smoke.api_root("https://api/api/v1/") == "https://api/api/v1"
    assert smoke.api_root("http://127.0.0.1:1234") == "http://127.0.0.1:1234/api/v1"
    with pytest.raises(ValueError):
        smoke.api_root("http://example.org")


async def test_lost_create_response_recovers_only_own_scan(monkeypatch):
    http = MagicMock()
    factory = MagicMock()
    factory.return_value.__aenter__.return_value = http
    monkeypatch.setattr(smoke.aiohttp, "ClientSession", factory)
    scan, sid = str(uuid4()), str(uuid4())
    monkeypatch.setattr(smoke, "uuid4", lambda: scan)
    http.post.return_value.__aenter__.side_effect = TimeoutError()
    r = http.get.return_value.__aenter__.return_value
    r.raise_for_status = MagicMock()
    r.json = AsyncMock(
        return_value=[{"id": str(uuid4()), "scanId": str(uuid4())}, {"id": sid, "scanId": scan}]
    )
    delete = AsyncMock()
    monkeypatch.setattr(smoke, "cleanup", delete)
    report = {}
    with pytest.raises(TimeoutError):
        await smoke.run("https://api", 10, True, report)
    delete.assert_awaited_once_with(http, "https://api/api/v1/scenes/" + sid)
    assert report["deleted"]


async def test_unexpected_signaling_endpoint_fails_before_join(monkeypatch):
    http = MagicMock()
    factory = MagicMock()
    factory.return_value.__aenter__.return_value = http
    monkeypatch.setattr(smoke.aiohttp, "ClientSession", factory)
    r = http.post.return_value.__aenter__.return_value
    r.raise_for_status = MagicMock()
    r.json = AsyncMock(side_effect=[{"id": str(uuid4())}, {"url": "wss://wrong.invalid"}])
    delete = AsyncMock()
    monkeypatch.setattr(smoke, "cleanup", delete)
    with pytest.raises(ValueError, match="Wrong room"):
        await smoke.run("https://api", 5, True, {}, "wss://room.invalid")
    delete.assert_awaited_once()


def test_failed_request_reports_only_method_route_and_status(capsys, monkeypatch):
    import asyncio

    import aiohttp
    from multidict import CIMultiDict, CIMultiDictProxy
    from yarl import URL

    from scripts import prod_smoke

    info = aiohttp.RequestInfo(
        URL("https://api/api/v1/scenes/0a1b2c3d-0000-4000-8000-00000000abcd/snapshot?t=secret"),
        "GET",
        CIMultiDictProxy(CIMultiDict({"Authorization": "Bearer hush"})),
    )

    async def fail(*args, **kwargs):
        raise aiohttp.ClientResponseError(info, (), status=409, message="body secret")

    monkeypatch.setattr(prod_smoke, "run", fail)
    monkeypatch.setenv("API_WRITE_TOKEN", "x")
    monkeypatch.setattr("sys.argv", ["prod_smoke", "https://api/api/v1"])
    assert asyncio.run(prod_smoke.main()) == 1
    out = capsys.readouterr().out
    assert '"failed": "GET /api/v1/scenes/{id}/snapshot 409"' in out
    assert "secret" not in out and "hush" not in out and "0a1b2c3d" not in out


def test_first_live_element_counts_only_worker_state_after_the_phone_joined(monkeypatch):
    first = smoke.FirstLive()

    def packet(identity, topic="state"):
        data = MagicMock(topic=topic)
        data.participant.identity = identity
        return data

    first.receive(packet("worker:a"))
    assert first.seconds is None  # before the phone joined
    first.start = 10.0
    monkeypatch.setattr(smoke.time, "monotonic", lambda: 11.5)
    first.receive(packet("sensor:phone"))
    first.receive(packet("worker:a", topic="pose"))
    assert first.seconds is None
    first.receive(packet("worker:a"))
    monkeypatch.setattr(smoke.time, "monotonic", lambda: 20.0)
    first.receive(packet("worker:b"))
    assert first.seconds == 1.5


class FakeFly:
    def __init__(self, stops_after=2):
        self.machines = {
            "hex-scene-room": {"r1": "started"},
            "hex-scene-services": {"s1": "started", "gone": "destroyed"},
        }
        self.lists = 0
        self.stops_after = stops_after
        self.stopped = []

    def __call__(self, *args):
        if args[:2] == ("machines", "list"):
            self.lists += 1
            app = args[3]
            if self.lists > self.stops_after:
                for machine in self.stopped:
                    for states in self.machines.values():
                        if machine in states:
                            states[machine] = "stopped"
            return json.dumps([{"id": k, "state": v} for k, v in self.machines[app].items()])
        assert args[:2] == ("machine", "stop")
        self.stopped.append(args[2])
        return ""


async def test_cold_mode_stops_both_apps_and_waits_until_stopped():
    fly = FakeFly()
    report = {}
    await smoke.stop_live(report, run=fly, poll=0)
    assert fly.stopped == ["r1", "s1"]
    assert all(s in ("stopped", "destroyed") for a in fly.machines.values() for s in a.values())
    assert report["coldStoppedSeconds"] >= 0


async def test_cold_mode_gives_up_on_machines_that_never_stop():
    fly = FakeFly(stops_after=10**9)
    with pytest.raises(TimeoutError):
        await smoke.stop_live({}, run=fly, timeout=0, poll=0)


async def test_wake_polls_until_both_are_up(monkeypatch):
    http = MagicMock()
    answers = [
        {"room": "starting", "services": "starting"},
        {"room": "up", "services": "starting"},
        {"room": "up", "services": "up"},
    ]
    response = http.post.return_value.__aenter__.return_value
    response.raise_for_status = MagicMock()
    response.json = AsyncMock(side_effect=answers)
    report = {}
    await smoke.wake(http, "https://api/api/v1", report, poll=0)
    assert http.post.call_args.args == ("https://api/api/v1/live/wake",)
    assert report["wake"]["first"] == answers[0] and report["wake"]["upSeconds"] >= 0


def test_cold_needs_a_fly_token(capsys, monkeypatch):
    import asyncio

    monkeypatch.setenv("API_WRITE_TOKEN", "x")
    monkeypatch.delenv("FLY_API_TOKEN", raising=False)
    monkeypatch.setattr("sys.argv", ["prod_smoke", "https://api", "--cold"])
    with pytest.raises(SystemExit):
        asyncio.run(smoke.main())
