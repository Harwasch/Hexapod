import asyncio
import json
from typing import Any

import pytest
from livekit import rtc

import link

TOKEN = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ3b3JrZXIifQ.c2lnbmF0dXJlLXNpZ25hdHVyZQ"


@pytest.mark.parametrize(
    ("message", "stage", "reason"),
    [
        (
            "engine: connection error: wait_pc_connection timed out",
            "media",
            "wait_pc_connection timed out",
        ),
        ("engine: signal failure: ws failure: 401", "signal", "signal"),
        ("something else", "join", "other"),
        ("signal failure: bad ice-ufrag abc a=ice-pwd:xyz", "signal", "signal"),
        ("Received STUN request with bad remote username xY89", "join", "other"),
        ("join failed: Authorization: Bearer demo.write-1234", "signal", "other"),
    ],
)
def test_join_failure_names_stage_without_credentials(
    message: str, stage: str, reason: str
) -> None:
    assert link.join_failure(message) == (stage, reason)


class Room:
    def __init__(self, error: str | None = None, stats: Any = None):
        self.error, self.stats = error, stats
        self.calls: list[tuple[str, str, bool]] = []

    async def connect(self, url: str, token: str, options: rtc.RoomOptions) -> None:
        self.calls.append((url, token, options.auto_subscribe))
        if self.error:
            raise rtc.ConnectError(self.error)

    async def get_rtc_stats(self) -> Any:
        if self.stats is None:
            raise RuntimeError("the room isn't connected")
        return self.stats


def events(out: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in out.splitlines()]


async def test_join_logs_one_failure_line_and_reraises(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SCENE_URL", "https://api/api/v1/scenes/abc")
    room = Room("engine: connection error: wait_pc_connection timed out")
    with pytest.raises(rtc.ConnectError):
        await link.join(room, {"url": "wss://room", "token": TOKEN}, "buildup")  # type: ignore[arg-type]
    out = capsys.readouterr().out
    assert TOKEN not in out
    assert events(out) == [
        {
            "event": "room_join_failed",
            "worker": "buildup",
            "scene": "abc",
            "stage": "media",
            "reason": "wait_pc_connection timed out",
        }
    ]


async def test_join_logs_selected_path(capsys: pytest.CaptureFixture[str]) -> None:
    def stat(kind: str, id: str, **body: Any) -> rtc.stats.RtcStats:
        item = rtc.stats.RtcStats()
        part = getattr(item, kind)
        part.rtc.id = id
        for field, value in body.items():
            getattr(part, field).CopyFrom(value)
        return item

    report = [
        stat("transport", "T", transport=rtc.stats.TransportStats(selected_candidate_pair_id="P")),
        stat(
            "candidate_pair",
            "P",
            candidate_pair=rtc.stats.CandidatePairStats(remote_candidate_id="R"),
        ),
        stat(
            "remote_candidate",
            "R",
            candidate=rtc.stats.IceCandidateStats(
                address="fdaa::2", port=7882, protocol="udp", username_fragment="secretufrag"
            ),
        ),
    ]

    class Stats:
        subscriber_stats = report
        publisher_stats: tuple[Any, ...] = ()

    room = Room(stats=Stats())
    options = rtc.RoomOptions(auto_subscribe=False)
    await link.join(room, {"url": "wss://room", "token": TOKEN}, "agent", options)  # type: ignore[arg-type]
    out = capsys.readouterr().out
    assert room.calls == [("wss://room", TOKEN, False)]
    assert "secretufrag" not in out
    assert events(out)[0]["path"] == "udp fdaa::2:7882 host"


async def test_join_succeeds_without_stats(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SCENE_URL", raising=False)
    await link.join(Room(), {"url": "wss://room", "token": TOKEN}, "refine")  # type: ignore[arg-type]
    assert events(capsys.readouterr().out)[0] == {
        "event": "room_joined",
        "worker": "refine",
        "scene": None,
        "path": None,
    }


async def test_stuck_stats_cannot_stall_a_join(capsys: pytest.CaptureFixture[str]) -> None:
    class Stuck(Room):
        async def get_rtc_stats(self) -> Any:
            await asyncio.sleep(60)

    await asyncio.wait_for(link.join(Stuck(), {"url": "wss://r", "token": TOKEN}, "agent"), 5)  # type: ignore[arg-type]
    assert events(capsys.readouterr().out)[0]["path"] is None
