import json
import socket
from ipaddress import ip_address
from pathlib import Path

import numpy as np
import pytest

from hub.config import generate
from protocol import Packet
from scripts.stack import port
from sim.room import BASE, FIXED, export, path, render, world


@pytest.mark.parametrize("kind", [socket.SOCK_STREAM, socket.SOCK_DGRAM])
def test_room_port_probe_covers_livekit_media_interfaces(monkeypatch, kind):
    dual = socket.has_dualstack_ipv6()

    class Probe(socket.socket):
        def bind(self, address):
            super().bind(address)
            # A loopback-only bind can succeed while another interface owns
            # the same port. Check the actual reservation before it closes.
            assert ip_address(self.getsockname()[0]).is_unspecified
            if dual:
                assert self.family == socket.AF_INET6
                assert not self.getsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY)

    monkeypatch.setattr(socket, "socket", Probe)
    assert port(kind) > 0


def test_room(tmp_path: Path) -> None:
    events = json.loads(Path("sim/timeline.json").read_text())
    assert world(0, events) == BASE
    assert world(9, events) != BASE
    assert len(world(15, events)) > len(BASE) == len(world(21, events))
    export(tmp_path / "truth.json", events)
    rgb, depth = render(BASE, path(0), 360)
    assert rgb.shape == (360, 640, 3) and np.count_nonzero(depth) > 0
    assert not np.array_equal(rgb, render(BASE, FIXED[0], 360)[0])
    packet = BASE[0].mesh(5, 12, "add")
    assert Packet.decode(packet.encode()).indices == packet.indices
    result = generate(Path("hub/sensors.json"), tmp_path, 8900, True)
    assert result[0]["simulated"] and "pose" not in result[0]
    assert list(FIXED[0]) not in result[0]["registration"]["candidates"]
    config = json.loads((tmp_path / "go2rtc.json").read_text())
    assert all(s.startswith("exec:") for s in config["streams"].values())


def test_spatial_scan_updates_and_uncertainty():
    import numpy as np

    from buildup.geometry import Frame
    from sim.lidar import LENS, Chunks, reported, returns
    from sim.room import path, render

    rng = np.random.default_rng(6)
    chunks = Chunks()
    for i in range(3):
        p = path(i)
        rgb, ideal = render(BASE, p, 360)
        mm, conf = returns(ideal, rgb, rng)
        assert set(np.unique(conf)) == {0, 1, 2}
        assert np.any((mm > 0) & (conf == 0))
        assert np.any((mm == 0) & (ideal > 0))
        chunks.integrate(Frame("phone", i, np.array(reported(p, i)), LENS, mm, rgb), conf)
    assert len(chunks.cells) > 15
    for k in chunks.cells:
        packet = chunks.packet(k, 0)
        assert packet.color == 0 and len(packet.encode()) < 15 * 1024
        assert chunks.packet(k, 1).kind == "update"
        xyz = np.array(packet.values).reshape(-1, 3)
        centers = xyz[np.array(packet.indices).reshape(-1, 3)].mean(1)
        assert len(np.unique(np.floor(centers), axis=0)) == 1
    assert reported(p, 3.99) != reported(p, 4)


def test_mesh_packet_shares_vertices_without_welding_nearby_returns():
    from sim.lidar import Chunks

    room = Chunks()
    faces = np.array([[[1, 2, 3], [4, 5, 6], [7, 8, 9]], [[1, 2, 3.01], [7, 8, 9], [4, 5, 6]]])
    room.cells[7] = faces
    packet = Packet.decode(room.packet(7, 100).encode())
    assert len(packet.values) == 4 * 3
    np.testing.assert_allclose(
        np.array(packet.values).reshape(-1, 3)[list(packet.indices)], faces.reshape(-1, 3)
    )


def test_hub_protects_config_even_on_replacement(tmp_path: Path) -> None:
    import os
    from stat import S_IMODE

    sensors = tmp_path / "sensors.json"
    sensors.write_text("[]")
    root = tmp_path / "runtime"
    root.mkdir()
    root.chmod(0o755)
    config = root / "go2rtc.json"
    original = tmp_path / "old-config"
    original.write_text("unrelated")
    config.symlink_to(original)
    previous = os.umask(0)
    try:
        generate(sensors, root, 8900, True)
        assert S_IMODE(root.stat().st_mode) == 0o700
        assert S_IMODE(config.stat().st_mode) == 0o600
        assert original.read_text() == "unrelated"
        config.chmod(0o644)
        generate(sensors, root, 8900, True)
        assert S_IMODE(config.stat().st_mode) == 0o600
    finally:
        os.umask(previous)
