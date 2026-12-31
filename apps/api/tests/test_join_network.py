import socket
from unittest.mock import Mock

import pytest


def test_loopback_lookup() -> None:
    for host in ("localhost", "127.0.0.1", "::1"):
        assert socket.getaddrinfo(host, None)


def test_network_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.conftest import local_network

    connect, connect_ex, lookup = Mock(), Mock(), Mock()
    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    local_network(monkeypatch)
    with socket.socket() as sock, socket.socket(socket.AF_UNIX) as local:
        for operation in (sock.connect, sock.connect_ex):
            for host in ("localhost", "127.0.0.1", "::1"):
                operation((host, 0))
            for host in ("example.com", "192.0.2.1", "2001:db8::1"):
                with pytest.raises(PermissionError):
                    operation((host, 0))
        local.connect("test.sock")
        local.connect_ex("test.sock")
    assert connect.call_count == connect_ex.call_count == 4
    for host in ("example.com", "192.0.2.1", "2001:db8::1"):
        with pytest.raises(PermissionError):
            socket.getaddrinfo(host, None)
    lookup.assert_not_called()
