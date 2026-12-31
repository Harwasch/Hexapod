"""Builder commands. Neither takes a path to the original input room."""

import argparse
import json
import socket
import sys
from pathlib import Path
from typing import Any


def propose(endpoint: Path, data: bytes) -> dict[str, Any]:
    with socket.socket(socket.AF_UNIX) as sock:
        sock.connect(str(endpoint))
        sock.sendall(data)
        sock.shutdown(socket.SHUT_WR)
        with sock.makefile("rb") as stream:
            reply = json.load(stream)
    if not isinstance(reply, dict) or "error" in reply:
        raise ValueError("proposal refused")
    return reply


def main() -> int:
    parser = argparse.ArgumentParser(prog="room-bench")
    tools = parser.add_subparsers(dest="tool", required=True)
    check_parser = tools.add_parser("check")
    check_parser.add_argument("--out", type=Path, default=Path("checks"))
    for tool in (check_parser, tools.add_parser("propose")):
        tool.add_argument("model", type=Path, nargs="?", default=Path("room.glb"))
    args = parser.parse_args()
    try:
        data = args.model.read_bytes()
        if args.tool == "check":
            from .scores import check

            report = check(Path("/training"), data, args.out)
        else:
            report = propose(Path("/run/judge.sock"), data)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(json.dumps({"error": str(exc)}))
        return 1
    print(json.dumps(report, allow_nan=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
