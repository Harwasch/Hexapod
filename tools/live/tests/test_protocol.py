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
    for kind, hexdata in v["packets"].items():
        packet = Packet.decode(bytes.fromhex(hexdata))
        assert packet.kind == kind and packet.ms == 1797732123456
        assert packet.encode().hex() == hexdata
    assert offset(10, 20, 14) == 8
