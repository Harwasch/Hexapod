"""Render only addresses. LIVEKIT_KEYS stays in the server's environment."""

import os
import socket
from ipaddress import IPv4Address


def configure(template: str, public: str) -> str:
    advertised = IPv4Address(public)
    local = IPv4Address(socket.gethostbyname("fly-global-services"))
    # A missing interface silently leaves LiveKit with no UDP mux sockets.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind((str(local), 7882))
    return template.replace("@PUBLIC@", str(advertised)).replace("@LOCAL@", str(local))


if __name__ == "__main__":
    if not os.getenv("LIVEKIT_KEYS"):
        raise SystemExit("LIVEKIT_KEYS required")
    os.environ["LIVEKIT_CONFIG"] = configure(
        os.environ["LIVEKIT_CONFIG"], os.environ["ROOM_PUBLIC_IP"]
    )
    os.execlp("livekit-server", "livekit-server")
