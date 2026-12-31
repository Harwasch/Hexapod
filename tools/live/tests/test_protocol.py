import json
from pathlib import Path

from protocol import PRESETS, Dial, Packet, offset


def test_vectors():
    v = json.loads(
        (Path(__file__).resolve().parents[3] / "packages/live/fixtures/v1.json").read_text()
    )
    assert {k: list(p) for k, p in PRESETS.items()} == v["presets"]
    for entry in v["controls"]:
        body = entry["body"]
        assert json.dumps(json.loads(body), sort_keys=True, separators=(",", ":")) == body
    d = Dial("Idle")
    for ms, difference, pin, level in v["steps"]:
        d.pin = pin or None
        assert d.step(ms, difference) == level
    for ms, duration, pin, level in v["boostSteps"]:
        d.pin = pin or None
        d.boost(ms, duration)
        assert d.step(ms, 0) == level
    for kind, hexdata in v["packets"].items():
        packet = Packet.decode(bytes.fromhex(hexdata))
        assert packet.kind == kind and packet.ms == 1797732123456
        assert packet.encode().hex() == hexdata
    assert offset(10, 20, 14) == 8


def test_boost_only_from_worker_for_this_sensor(monkeypatch):
    from unittest.mock import MagicMock

    from link import Publisher

    s = MagicMock(sid="a", dial=Dial("Idle"))
    monkeypatch.setattr("link.ms", lambda: 100)

    def send(identity, sensor, duration):
        Publisher.control(
            s,
            MagicMock(
                participant=MagicMock(identity=identity),
                topic="boost",
                data=json.dumps({"sensorId": sensor, "ms": duration}),
            ),
        )

    send("viewer:x", "a", 20000)
    send("worker:x", "b", 20000)
    send("worker:x", "a", True)
    assert s.dial.step(101, 0) == "Idle"
    send("worker:x", "a", 20000)
    assert s.dial.step(15099, 0) == "Watch"
    assert s.dial.step(15100, 0) == "Idle"
