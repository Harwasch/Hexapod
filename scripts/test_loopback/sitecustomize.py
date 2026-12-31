"""Socket guard for data rights tests and their child Python processes."""

import ipaddress
import sys


def loopback(event: str, args: tuple[object, ...]) -> None:
    if event in {"socket.connect", "socket.sendto", "socket.sendmsg"}:
        address = args[1]
        if not isinstance(address, tuple):
            return  # Unix domain socket
        host = address[0]
    elif event in {"socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr"}:
        host = args[0]
    else:
        return
    if host in (None, "", "localhost"):
        return
    if isinstance(host, bytes):
        host = host.decode()
    try:
        if ipaddress.ip_address(str(host).split("%")[0]).is_loopback:
            return
    except ValueError:
        pass
    raise OSError("Only loopback is available")


if __name__ == "sitecustomize":
    sys.addaudithook(loopback)
