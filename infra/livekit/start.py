"""Render only addresses. LIVEKIT_KEYS stays in the server's environment."""

import os
import socket
from ipaddress import IPv4Address, IPv6Address


def configure(template: str, public: str, private: str) -> str:
    advertised = IPv4Address(public)
    local = IPv4Address(socket.gethostbyname("fly-global-services"))
    # Fly-internal clients cannot reach the public anycast UDP port, so the
    # machine's 6PN address is a second, unrewritten host candidate for them.
    sixpn = IPv6Address(private)
    if not sixpn.is_private or sixpn.is_link_local:
        raise ValueError("FLY_PRIVATE_IP is not a 6PN address")
    # A missing interface silently leaves LiveKit with no UDP mux sockets.
    for family, address in ((socket.AF_INET, str(local)), (socket.AF_INET6, str(sixpn))):
        with socket.socket(family, socket.SOCK_DGRAM) as probe:
            probe.bind((address, 7882))
    return (
        template.replace("@PUBLIC@", str(advertised))
        .replace("@LOCAL@", str(local))
        .replace("@PRIVATE@", str(sixpn))
    )


if __name__ == "__main__":
    if not os.getenv("LIVEKIT_KEYS"):
        raise SystemExit("LIVEKIT_KEYS required")
    os.environ["LIVEKIT_CONFIG"] = configure(
        os.environ["LIVEKIT_CONFIG"], os.environ["ROOM_PUBLIC_IP"], os.environ["FLY_PRIVATE_IP"]
    )
    os.execlp("livekit-server", "livekit-server")
