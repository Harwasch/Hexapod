"""Builder commands restricted to staged training inputs."""

import argparse
import json
import os
import socket
import sys
from pathlib import Path
from typing import Any

TRAINING = Path("/training")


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
    if os.environ.get("ROOM_ROUTE") == "C":
        fitting = tools.add_parser("fit")
        fitting.add_argument("name")
        fitting.add_argument("--model", type=Path, default=Path("room.glb"))
        fitting.add_argument("--out", type=Path, default=Path("fit.glb"))
        fitting.add_argument("--scale", action="store_true")
    args = parser.parse_args()
    try:
        if args.tool == "check":
            from .scores import check

            report = check(TRAINING, args.model.read_bytes(), args.out)
        elif args.tool == "fit":
            from .editing import edit
            from .fit import fit

            report = edit(
                TRAINING,
                args.model,
                args.out,
                "fit",
                {"name": args.name, "scale": args.scale},
                lambda data, cameras: fit(data, cameras, args.name, scale=args.scale),
            )
        else:
            report = propose(Path("/run/judge.sock"), args.model.read_bytes())
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(json.dumps({"error": str(exc)}))
        return 1
    print(json.dumps(report, allow_nan=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
