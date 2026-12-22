"""Render only addresses. LIVEKIT_KEYS stays in the server's environment."""

import os
import socket
from ipaddress import IPv4Address, IPv6Address, IPv6Network

SIXPN = IPv6Network("fdaa::/16")


def private_address(private: str | None) -> IPv6Address | None:
    """The 6PN address, or None when it is missing, invalid or cannot be bound."""
    try:
        sixpn = IPv6Address(private or "")
        if sixpn not in SIXPN or sixpn.scope_id is not None:
            raise ValueError("not a 6PN address")
        with socket.socket(socket.AF_INET6, socket.SOCK_DGRAM) as probe:
            probe.bind((str(sixpn), 7882))
    except (ValueError, OSError) as exc:
        # Phones only need the public path: never take the room down over 6PN.
        print(f"room: 6PN media path disabled ({type(exc).__name__}: {exc})", flush=True)
        return None
    return sixpn


def configure(template: str, public: str, private: str | None) -> str:
    advertised = IPv4Address(public)
    local = IPv4Address(socket.gethostbyname("fly-global-services"))
    # A missing interface silently leaves LiveKit with no UDP mux sockets.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind((str(local), 7882))
    # Fly-internal clients cannot reach the public anycast UDP port, so the
    # machine's 6PN address is a second, unrewritten host candidate for them.
    sixpn = private_address(private)
    rendered = template.replace("@PUBLIC@", str(advertised)).replace("@LOCAL@", str(local))
    if sixpn is None:
        return rendered.replace(', "@PRIVATE@/128"', "")
    return rendered.replace("@PRIVATE@", str(sixpn))


if __name__ == "__main__":
    if not os.getenv("LIVEKIT_KEYS"):
        raise SystemExit("LIVEKIT_KEYS required")
    os.environ["LIVEKIT_CONFIG"] = configure(
        os.environ["LIVEKIT_CONFIG"], os.environ["ROOM_PUBLIC_IP"], os.getenv("FLY_PRIVATE_IP")
    )
    os.execlp("livekit-server", "livekit-server")
