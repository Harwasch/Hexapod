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


def evaluate(args: argparse.Namespace) -> dict[str, Any]:
    """Record both common commands in the same timeline as route C edits."""
    from .scores import check

    log = Path("tools.jsonl")
    if log.is_symlink() or (log.exists() and not log.is_file()):
        raise ValueError("expected a local tool log")
    entry: dict[str, Any] = {"tool": args.tool, "input": str(args.model)}
    with log.open("a") as stream:
        try:
            data = args.model.read_bytes()
            if args.tool == "check":
                report = check(TRAINING, data, args.out)
            else:
                report = propose(Path("/run/judge.sock"), data)
            entry["result"] = report
            return report
        except Exception:
            entry["error"] = "evaluation refused"
            raise
        finally:
            print(json.dumps(entry, allow_nan=False), file=stream)


def main() -> int:
    parser = argparse.ArgumentParser(prog="room-bench")
    tools = parser.add_subparsers(dest="tool", required=True)
    check_parser = tools.add_parser("check")
    check_parser.add_argument("--out", type=Path, default=Path("checks"))
    for tool in (check_parser, tools.add_parser("propose")):
        tool.add_argument("model", type=Path, nargs="?", default=Path("room.glb"))
    if os.environ.get("ROOM_ROUTE") == "C":
        for name in ("fit", "paint", "overlaps", "physics"):
            editor = tools.add_parser(name)
            if name in ("fit", "paint"):
                editor.add_argument("name")
            if name == "overlaps":
                editor.add_argument("--fix", action="store_true")
            editor.add_argument("--model", type=Path, default=Path("room.glb"))
            editor.add_argument("--out", type=Path, default=Path(name + ".glb"))
            if name == "fit":
                editor.add_argument("--scale", action="store_true")
    args = parser.parse_args()
    try:
        if args.tool in ("check", "propose"):
            report = evaluate(args)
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
        elif args.tool == "paint":
            from .editing import edit
            from .paint import paint

            report = edit(
                TRAINING,
                args.model,
                args.out,
                "paint",
                {"name": args.name},
                lambda data, cameras: paint(data, cameras, args.name),
            )
        elif args.tool == "overlaps":
            from .editing import edit
            from .overlaps import overlaps

            report = edit(
                TRAINING,
                args.model,
                args.out,
                "overlaps",
                {"fix": args.fix},
                lambda data, cameras: overlaps(data, cameras, fix=args.fix),
            )
        else:
            from .editing import edit
            from .physics import physics

            report = edit(TRAINING, args.model, args.out, "physics", {}, physics)

    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(json.dumps({"error": str(exc)}))
        return 1
    print(json.dumps(report, allow_nan=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
